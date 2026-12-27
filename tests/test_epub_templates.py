"""Pruebas de plantillas de decisiones de corrección/ONIX."""

from __future__ import annotations

import unittest

from epub_templates import (
    SCHEMA,
    TemplateError,
    build_template,
    template_from_json,
    template_to_json,
    validate_template,
)


class TestEpubTemplates(unittest.TestCase):
    def test_build_and_roundtrip_json(self):
        template = build_template(
            name=" Plantilla editorial ",
            metadata_confirm_keys=["dcterms:conformsTo", "schema:accessibilityHazard", "dcterms:conformsTo"],
            content_confirm_kinds=["html_lang", "main_landmark"],
            onix_manual={
                "epub_accessibility": "EPUB Accessibility 1.1",
                "wcag_level": "AA",
                "high_contrast": True,
                "dyslexia_readability": False,
                "summary": "  ",
            },
            acronyms={
                "OC": {
                    "status": "approved",
                    "expansion": "Organización Comunitaria",
                    "glossary": True,
                },
                "ZZZ": {"status": "ignored", "expansion": ""},
                "MAL": {"status": "approved", "expansion": ""},
            },
        )
        self.assertEqual(template["schema"], SCHEMA)
        self.assertEqual(template["name"], "Plantilla editorial")
        self.assertEqual(
            template["metadata_confirm_keys"],
            ["dcterms:conformsTo", "schema:accessibilityHazard"],
        )
        self.assertEqual(
            template["content_confirm_kinds"], ["html_lang", "main_landmark"]
        )
        self.assertEqual(template["onix_manual"]["wcag_level"], "AA")
        self.assertTrue(template["onix_manual"]["high_contrast"])
        self.assertFalse(template["onix_manual"]["dyslexia_readability"])
        self.assertNotIn("summary", template["onix_manual"])
        self.assertEqual(
            template["acronyms"]["OC"]["expansion"], "Organización Comunitaria"
        )
        self.assertTrue(template["acronyms"]["OC"]["glossary"])
        self.assertEqual(template["acronyms"]["ZZZ"]["status"], "ignored")
        self.assertNotIn("MAL", template["acronyms"])

        text = template_to_json(template)
        restored = template_from_json(text)
        self.assertEqual(restored, template)

    def test_validate_rejects_invalid_template(self):
        with self.assertRaises(TemplateError):
            validate_template([])
        with self.assertRaises(TemplateError):
            validate_template({"schema": "otra/1"})
        with self.assertRaises(TemplateError):
            validate_template(
                {"schema": SCHEMA, "metadata_confirm_keys": "no-lista"}
            )
        with self.assertRaises(TemplateError):
            validate_template({"schema": SCHEMA, "onix_manual": ["no"]})
        with self.assertRaises(TemplateError):
            template_from_json("{roto")

    def test_empty_template_is_valid(self):
        template = validate_template({"schema": SCHEMA})
        self.assertEqual(template["metadata_confirm_keys"], [])
        self.assertEqual(template["content_confirm_kinds"], [])
        self.assertEqual(template["onix_manual"], {})


if __name__ == "__main__":
    unittest.main()
