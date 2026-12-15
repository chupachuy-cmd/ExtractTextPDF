"""Pruebas de inventario MathML, recortes, OCR y sustitución en normalizer."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from math_inventory import (
    approved_formulas,
    build_inventory,
    validate_inventory,
)
from math_crops import crop_formulas
from ocr_latex import ocr_inventory, recognize_image
from normalizer import _apply_inline_math_fragments, _approved_display_math_blocks

ROOT = Path(__file__).resolve().parents[1]
MATHML_BLOCK = (
    '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block" '
    'alttext="A unión B"><mi>A</mi></math>'
)
MATHML_INLINE = (
    '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline" '
    'alttext="A unión B"><mi>A</mi></math>'
)


class TestMathInventory(unittest.TestCase):
    def _candidates(self):
        return {
            "book": "cc440.pdf",
            "count": 3,
            "candidates": [
                {
                    "candidate_id": "p040-l01",
                    "page": 40,
                    "bbox": [100, 300, 200, 330],
                    "kind": "display",
                    "confidence": 0.95,
                    "text": "A ∪ B = {1,2}",
                    "text_normalized": "A ∪ B = {1,2}",
                    "fonts": ["CambriaMath"],
                    "reasons": ["ratio_matematico=0.9"],
                },
                {
                    "candidate_id": "p040-l02",
                    "page": 40,
                    "bbox": [100, 500, 200, 520],
                    "kind": "inline",
                    "confidence": 0.6,
                    "text": "library ieee; use ieee.std_logic_1164.all;",
                    "text_normalized": "library ieee; use ieee.std_logic_1164.all;",
                    "fonts": ["Courier"],
                    "reasons": [],
                },
                {
                    "candidate_id": "p041-l01",
                    "page": 41,
                    "bbox": [100, 100, 200, 120],
                    "kind": "inline",
                    "confidence": 0.5,
                    "text": "ver https://example.org/a=b",
                    "text_normalized": "ver https://example.org/a=b",
                    "fonts": [],
                    "reasons": [],
                },
            ],
        }

    def _existing(self):
        return {
            "book": "cc440",
            "formulas": [
                {
                    "id": "cc440-p040-f01",
                    "page": 40,
                    "bbox": [100, 300, 200, 330],
                    "kind": "display",
                    "latex": r"A \cup B",
                    "alt": "A unión B",
                    "mathml": MATHML_BLOCK,
                    "source": "manual",
                    "status": "approved",
                    "topic": "Conjuntos",
                }
            ],
        }

    def test_build_inventory_merges_and_classifies(self):
        inventory = build_inventory(
            self._candidates(),
            formulas_data=self._existing(),
            book="cc440",
        )
        self.assertEqual(inventory["book"], "cc440")
        self.assertEqual(inventory["total"], 3)
        by_id = {item["id"]: item for item in inventory["formulas"]}
        approved = by_id["cc440-p040-f01"]
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["latex"], r"A \cup B")
        self.assertEqual(approved["topic"], "Conjuntos")
        self.assertEqual(approved["text"], "A ∪ B = {1,2}")
        kinds = sorted(item["kind"] for item in inventory["formulas"])
        self.assertIn("code", kinds)
        self.assertIn("false_positive", kinds)
        self.assertEqual(inventory["counts"]["status"].get("approved"), 1)
        self.assertEqual(inventory["counts"]["status"].get("pending"), 2)

        self.assertEqual(validate_inventory(inventory), [])
        strict_issues = validate_inventory(inventory, require_resolved=True)
        self.assertEqual(len(strict_issues), 2)

        approved_list = approved_formulas(inventory)
        self.assertEqual(len(approved_list), 1)
        self.assertEqual(approved_list[0]["id"], "cc440-p040-f01")
        self.assertEqual(approved_list[0]["source_text"], "A ∪ B = {1,2}")

    def test_validate_inventory_flags_bad_mathml(self):
        inventory = {
            "book": "x",
            "formulas": [
                {
                    "id": "x-p001-f01",
                    "page": 1,
                    "kind": "display",
                    "status": "approved",
                    "latex": "x",
                    "alt": "",
                    "mathml": "<math><mi>x</mi></math>",
                }
            ],
        }
        issues = validate_inventory(inventory)
        joined = " ".join(issues)
        self.assertIn("sin alt", joined)
        self.assertIn("namespace", joined)


class TestMathCropsAndOcr(unittest.TestCase):
    def test_ocr_updates_only_pending_and_preserves_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            crops = Path(tmp)
            (crops / "f1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            inventory = {
                "formulas": [
                    {
                        "id": "f1",
                        "page": 1,
                        "kind": "display",
                        "status": "pending",
                        "latex": "",
                    },
                    {
                        "id": "f2",
                        "page": 1,
                        "kind": "display",
                        "status": "approved",
                        "latex": "x",
                        "mathml": MATHML_BLOCK,
                        "alt": "x",
                    },
                    {
                        "id": "f3",
                        "page": 1,
                        "kind": "display",
                        "status": "rejected",
                    },
                ]
            }
            calls = []

            def fake_recognize(path, engine):
                calls.append((Path(path).name, engine))
                return {"latex": "x^2 + 1", "confidence": 0.91, "engine": "fake"}

            updated = ocr_inventory(
                inventory,
                crops,
                engine="fake",
                recognize=fake_recognize,
            )
            formulas = {item["id"]: item for item in updated["inventory"]["formulas"]}
            self.assertEqual(calls, [("f1.png", "fake")])
            self.assertEqual(formulas["f1"]["status"], "needs_review")
            self.assertEqual(formulas["f1"]["latex"], "x^2 + 1")
            self.assertEqual(formulas["f1"]["source"], "ocr")
            self.assertEqual(formulas["f2"]["status"], "approved")
            self.assertEqual(formulas["f3"]["status"], "rejected")
            self.assertEqual(updated["report"]["processed"], 1)
            self.assertEqual(updated["report"]["errors"], [])

    def test_recognize_manual_engine_is_explicit_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.png"
            path.write_bytes(b"x")
            with self.assertRaises(RuntimeError):
                recognize_image(path, "manual")

    @unittest.skipUnless(
        (ROOT / "ccpdfs" / "cc440.pdf").is_file(), "Se necesita ccpdfs/cc440.pdf"
    )
    def test_crop_real_formula(self):
        with tempfile.TemporaryDirectory() as tmp:
            inventory = self._existing()
            report = crop_formulas(
                ROOT / "ccpdfs" / "cc440.pdf",
                inventory,
                Path(tmp) / "crops",
                margin=6,
                dpi=150,
            )
            self.assertEqual(report["generated"], 1)
            crop = Path(report["crops"][0]["crop"])
            self.assertTrue(crop.is_file())
            self.assertTrue(crop.read_bytes().startswith(b"\x89PNG"))

    def _existing(self):
        return {
            "book": "cc440",
            "formulas": [
                {
                    "id": "cc440-p040-f01",
                    "page": 40,
                    "bbox": [120.5, 314.5, 257.9, 381.5],
                    "kind": "display",
                    "status": "approved",
                }
            ],
        }


class TestMathNormalizerIntegration(unittest.TestCase):
    def test_approved_display_formula_replaces_bbox_block(self):
        blocks = [
            {
                "bbox": (100, 300, 250, 330),
                "lines": [
                    {
                        "bbox": (100, 300, 250, 330),
                        "spans": [{"text": "A ∪ B = {1,2}", "font": "CambriaMath", "size": 12}],
                    }
                ],
            },
            {
                "bbox": (100, 400, 400, 420),
                "lines": [
                    {
                        "bbox": (100, 400, 400, 420),
                        "spans": [{"text": "Prosa normal.", "font": "Times", "size": 11}],
                    }
                ],
            },
        ]
        formulas = [
            {
                "id": "cc440-p040-f01",
                "page": 40,
                "kind": "display",
                "status": "approved",
                "bbox": [100, 300, 250, 330],
                "mathml": MATHML_BLOCK,
                "latex": r"A \cup B",
                "alt": "A unión B",
            }
        ]
        fragments, remaining = _approved_display_math_blocks(
            blocks, formulas, eq_ids=set()
        )
        self.assertEqual(len(fragments), 1)
        self.assertIn("math-block", fragments[0][1])
        self.assertIn('id="cc440-p040-f01"', fragments[0][1])
        self.assertIn("<math", fragments[0][1])
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["lines"][0]["spans"][0]["text"], "Prosa normal.")

    def test_approved_inline_formula_replaces_text(self):
        fragments = [(0.0, "<p>La unión A ∪ B contiene los elementos.</p>")]
        formulas = [
            {
                "id": "cc440-p046-i01",
                "page": 46,
                "kind": "inline",
                "status": "approved",
                "source_text": "A ∪ B",
                "mathml": MATHML_INLINE,
                "alt": "A unión B",
            }
        ]
        result = _apply_inline_math_fragments(fragments, formulas)
        html = result[0][1]
        self.assertIn("math-inline", html)
        self.assertIn('data-formula-id="cc440-p046-i01"', html)
        self.assertNotIn("La unión A ∪ B contiene", html)
        self.assertIn("La unión <span", html)

    def test_aria_validator_ignores_mathml_mo_form_attribute(self):
        from aria_validate import validate_aria_document

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "math.xhtml"
            path.write_text(
                '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
                'lang="es"><head><title>Prueba</title></head><body><main>'
                "<p><math xmlns=\"http://www.w3.org/1998/Math/MathML\">"
                '<mo form="prefix">-</mo><mi>x</mi></math></p>'
                "</main></body></html>",
                encoding="utf-8",
            )
            issues = validate_aria_document(path)
        self.assertFalse(
            any("form apunta a un ID inexistente" in issue.message for issue in issues)
        )


if __name__ == "__main__":
    unittest.main()
