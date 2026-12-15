"""Pruebas del perfil de accesibilidad y exportación ONIX Issue 70."""

from __future__ import annotations

import unittest

from lxml import etree

from accessibility_profile import (
    build_accessibility_profile,
    derive_evidence,
    load_codelist_snapshot,
)
from onix_export import (
    ONIX_NS,
    build_onix_accessibility_xml,
    build_onix_audit,
    validate_onix_profile,
)


def _report(*, math=True, glossary=True, images=1, pagebreaks=10, valid=True):
    issues = [] if valid else [{"level": "error", "message": "fallo de prueba", "file": "x.xhtml"}]
    return {
        "book": {
            "title": "Libro de prueba",
            "language": "es",
            "epub_name": "libro.epub",
            "documents": 2,
            "images": images,
        },
        "languages": {
            "primary": "es",
            "tagged_parts": {"en": 1} if valid else {},
            "total_tagged_parts": 1 if valid else 0,
        },
        "acronyms": {
            "enabled": True,
            "total": 2 if glossary else 0,
            "glossary_generated": bool(glossary),
            "glossary_entries": 1 if glossary else 0,
        },
        "math": {
            "inventory": {"approved": 2 if math else 0, "pending": 0},
            "formulas_in_html": 2 if math else 0,
            "files_with_math": 1 if math else 0,
        },
        "validation": {
            "errors": 0 if valid else 1,
            "warnings": 0,
            "issues": issues,
        },
        "build": {"errors": 0, "warnings": 0, "issues": []},
        "epubcheck": {"available": True, "ok": valid},
        "structure": {
            "pagebreaks": pagebreaks if valid else 0,
            "images": images,
            "reflowable": True,
            "toc": True,
        },
    }


def _codes(profile):
    return [item["code"] for item in profile["features"]]


class TestOnixSnapshot(unittest.TestCase):
    def test_snapshot_issue_70_has_required_lists_and_new_codes(self):
        snapshot = load_codelist_snapshot()
        self.assertEqual(snapshot["issue"], 70)
        self.assertEqual(snapshot["date"], "2025-07-21")
        self.assertEqual(snapshot["doi"], "10.4400/akjh")
        self.assertIn("09", snapshot["lists"]["79"]["codes"])
        codes = snapshot["lists"]["196"]["codes"]
        for code in ("04", "17", "22", "38", "53", "82", "85", "88", "89", "91"):
            self.assertIn(code, codes)


class TestAccessibilityProfile(unittest.TestCase):
    def test_auto_features_without_math_or_glossary(self):
        profile = build_accessibility_profile(
            _report(math=False, glossary=False)
        )
        codes = _codes(profile)
        for code in ("11", "13", "14", "22", "29", "30", "32", "36", "40", "41"):
            self.assertIn(code, codes)
        for code in ("17", "53", "38"):
            self.assertNotIn(code, codes)
        # La conformidad nunca se infiere automáticamente.
        for code in ("04", "82", "85"):
            self.assertNotIn(code, codes)
            self.assertIn(code, [item["code"] for item in profile["withheld"]])

    def test_auto_features_with_math_glossary_and_language(self):
        profile = build_accessibility_profile(_report(math=True, glossary=True))
        codes = _codes(profile)
        for code in ("17", "53", "38", "22"):
            self.assertIn(code, codes)
        features = {item["code"]: item for item in profile["features"]}
        self.assertEqual(features["17"]["status"], "auto_verified")
        self.assertIn("mathml", features["17"]["evidence"])

    def test_images_zero_does_not_claim_alt_text(self):
        profile = build_accessibility_profile(_report(images=0))
        self.assertNotIn("14", _codes(profile))

    def test_invalid_epub_validation_blocks_auto_features(self):
        profile = build_accessibility_profile(_report(valid=False))
        self.assertEqual(_codes(profile), [])
        self.assertTrue(profile["withheld"])
        self.assertFalse(derive_evidence(_report(valid=False))["valid_epub"])

    def test_manual_conformance_certification_and_contacts(self):
        manual = {
            "epub_accessibility": "1.1",
            "wcag_version": "2.2",
            "wcag_level": "AA",
            "assessment_date": "2026-12-15",
            "summary": "Resumen revisado por el editor.",
            "accessibility_addendum": "Addendum de prueba.",
            "compliance_url": "https://example.org/compliance",
            "trusted_intermediary_url": "https://example.org/intermediary",
            "publisher_url": "https://example.org/accessibility",
            "compatibility_tested_url": "https://example.org/tests",
            "trusted_intermediary_contact": "intermediary@example.org",
            "publisher_contact": "access@example.org",
            "certification_name": "Certificadora Ejemplo",
            "certification_url": "https://example.org/cert",
            "certifier_credentialled_by_name": "Organismo Ejemplo",
            "certifier_credentialled_by_url": "https://example.org/credential",
            "reading_without_sight": True,
        }
        profile = build_accessibility_profile(_report(), manual=manual)
        codes = _codes(profile)
        for code in (
            "04", "82", "85", "91", "00", "92", "94", "95", "96", "97",
            "98", "99", "90", "93", "88", "89", "52",
        ):
            self.assertIn(code, codes)
        by_code = {item["code"]: item for item in profile["features"]}
        self.assertEqual(by_code["91"]["description"], "20261215")
        self.assertEqual(by_code["04"]["status"], "manual_verified")
        self.assertEqual(profile["warnings"], [])
        withheld = [item["code"] for item in profile["withheld"]]
        self.assertNotIn("04", withheld)
        self.assertNotIn("88", withheld)

    def test_invalid_manual_fields_produce_warnings(self):
        profile = build_accessibility_profile(
            _report(),
            manual={
                "assessment_date": "15/12/2026",
                "compliance_url": "no-es-url",
                "wcag_version": "9.9",
            },
        )
        joined = " ".join(profile["warnings"])
        self.assertIn("assessment_date", joined)
        self.assertIn("compliance_url", joined)
        self.assertIn("wcag_version", joined)
        self.assertNotIn("91", _codes(profile))
        self.assertNotIn("94", _codes(profile))


class TestOnixXmlExport(unittest.TestCase):
    def test_xml_fragment_uses_type_09_and_list_196(self):
        profile = build_accessibility_profile(_report(math=True, glossary=True))
        xml = build_onix_accessibility_xml(profile)
        root = etree.fromstring(xml.encode("utf-8"))
        self.assertEqual(root.tag, "{%s}Product" % ONIX_NS)
        features = root.xpath(
            "./onix:ProductFormFeature", namespaces={"onix": ONIX_NS}
        )
        self.assertEqual(len(features), len(profile["features"]))
        types = root.xpath(
            "./onix:ProductFormFeature/onix:ProductFormFeatureType/text()",
            namespaces={"onix": ONIX_NS},
        )
        self.assertTrue(all(value == "09" for value in types))
        values = root.xpath(
            "./onix:ProductFormFeature/onix:ProductFormFeatureValue/text()",
            namespaces={"onix": ONIX_NS},
        )
        self.assertIn("17", values)
        self.assertIn("22", values)
        self.assertIn("38", values)
        self.assertNotIn("04", values)

    def test_manual_summary_and_date_include_description(self):
        profile = build_accessibility_profile(
            _report(),
            manual={
                "summary": "Resumen accesible de prueba.",
                "assessment_date": "20261215",
            },
        )
        xml = build_onix_accessibility_xml(profile)
        root = etree.fromstring(xml.encode("utf-8"))
        rows = root.xpath(
            "./onix:ProductFormFeature", namespaces={"onix": ONIX_NS}
        )
        by_code = {}
        for row in rows:
            code = row.xpath(
                "./onix:ProductFormFeatureValue/text()",
                namespaces={"onix": ONIX_NS},
            )[0]
            desc = row.xpath(
                "./onix:ProductFormFeatureDescription/text()",
                namespaces={"onix": ONIX_NS},
            )
            by_code[code] = desc[0] if desc else ""
        self.assertEqual(by_code["00"], "Resumen accesible de prueba.")
        self.assertEqual(by_code["91"], "20261215")

    def test_invalid_code_and_missing_description_are_rejected(self):
        profile = {
            "features": [
                {"code": "17", "label": "x"},
                {"code": "999", "label": "inventado"},
                {"code": "00", "label": "summary"},
            ]
        }
        issues = validate_onix_profile(profile)
        joined = " ".join(issues)
        self.assertIn("desconocido", joined)
        self.assertIn("requiere ProductFormFeatureDescription", joined)
        with self.assertRaises(ValueError):
            build_onix_accessibility_xml(profile)

    def test_audit_payload_contains_evidence_and_issue(self):
        profile = build_accessibility_profile(_report())
        audit = build_onix_audit(profile)
        self.assertEqual(audit["codelist_issue"], 70)
        self.assertEqual(audit["source_doi"], "10.4400/akjh")
        self.assertTrue(audit["features"])
        self.assertIn("evidence", audit)
        self.assertIn("withheld", audit)


if __name__ == "__main__":
    unittest.main()
