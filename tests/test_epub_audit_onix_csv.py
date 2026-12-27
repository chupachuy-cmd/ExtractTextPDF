"""Pruebas de exportación CSV y ONIX List 196 desde auditoría/corrección."""

from __future__ import annotations

import csv
import io
import json
import unittest
import zipfile

from epub_audit_onix import build_audit_evidence, build_onix_from_audit_report
from epub_audit_report import audit_findings_to_csv
from epub_audit_service import audit_epub_bytes
from epub_fix_report import fix_report_to_csv
from epub_fix_service import fix_epub_bytes

MIMETYPE = "application/epub+zip"
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def _zip_epub(files: dict[str, bytes | str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, MIMETYPE)
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(name, content)
    return buffer.getvalue()


GOOD_FILES: dict[str, bytes | str] = {
    "META-INF/container.xml": CONTAINER,
    "OEBPS/content.opf": """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>
    <dc:title>Libro de prueba</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessModeSufficient">textual</meta>
    <meta property="schema:accessibilityFeature">readingOrder</meta>
    <meta property="schema:accessibilityFeature">structuralNavigation</meta>
    <meta property="schema:accessibilityFeature">tableOfContents</meta>
    <meta property="schema:accessibilityFeature">displayTransformability</meta>
    <meta property="schema:accessibilityHazard">none</meta>
    <meta property="schema:accessibilitySummary">Resumen de prueba.</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="chap1"/></spine>
</package>
""",
    "OEBPS/chap1.xhtml": """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Capítulo 1</title></head>
<body><main><h1>Capítulo 1</h1>
<p>Texto de prueba con <a href="https://example.org">enlace de ejemplo</a>.</p>
</main></body></html>
""",
    "OEBPS/nav.xhtml": """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Índice</title></head>
<body><main><h1>Índice</h1><nav epub:type="toc" aria-label="Índice"><ol>
<li><a href="chap1.xhtml">Capítulo 1</a></li>
</ol></nav></main></body></html>
""",
}

BAD_FILES: dict[str, bytes | str] = {
    "META-INF/container.xml": CONTAINER,
    "OEBPS/content.opf": """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:22222222-2222-2222-2222-222222222222</dc:identifier>
    <dc:title>Libro con carencias</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessibilityFeature">readingOrder</meta>
    <meta property="schema:accessibilityHazard">none</meta>
  </metadata>
  <manifest>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="img.png" media-type="image/png"/>
  </manifest>
  <spine><itemref idref="chap1"/></spine>
</package>
""",
    "OEBPS/chap1.xhtml": """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo 1</title></head>
<body><main><h1>Capítulo 1</h1>
<p><img src="img.png"/></p>
</main></body></html>
""",
    "OEBPS/img.png": (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    ),
}


class TestAuditCsvAndOnix(unittest.TestCase):
    def test_audit_findings_csv(self):
        report = audit_epub_bytes(_zip_epub(BAD_FILES), "malo.epub")
        text = audit_findings_to_csv(report)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), len(report["findings"]))
        self.assertIn("Código", rows[0])
        codes = {row["Código"] for row in rows}
        self.assertIn("IMG_ALT_MISSING", codes)
        for row in rows:
            self.assertTrue(row["Mensaje"])
            self.assertTrue(row["Severidad"])

    def test_onix_from_audit_report_uses_evidence_only(self):
        report = audit_epub_bytes(_zip_epub(GOOD_FILES), "out.epub")
        evidence = build_audit_evidence(report)
        self.assertTrue(evidence["toc"])
        self.assertTrue(evidence["reading_order"])
        self.assertTrue(evidence["language_tagging"])
        self.assertTrue(evidence["link_purposes"])
        self.assertFalse(evidence["short_alt_text"])
        self.assertFalse(evidence["described_math"])

        payload = build_onix_from_audit_report(report)
        profile = payload["profile"]
        codes = {item["code"] for item in profile["features"]}
        self.assertIn("11", codes)  # índice
        self.assertIn("13", codes)  # orden de lectura
        self.assertIn("22", codes)  # etiquetado de idioma
        self.assertIn("36", codes)  # apariencia modificable
        self.assertNotIn("14", codes)  # sin imágenes no se declara alt
        # Conformidad no confirmada: nunca se emite automáticamente.
        self.assertNotIn("04", codes)
        self.assertNotIn("85", codes)
        withheld = {item["code"] for item in profile["withheld"]}
        self.assertIn("04", withheld)
        self.assertIn("85", withheld)
        xml_text = payload["onix_xml"]
        self.assertIn("ProductFormFeature", xml_text)
        self.assertIn(">11<", xml_text)
        audit = payload["onix_audit"]
        self.assertEqual(audit["schema"], "makerhtmlcaps.onix_accessibility_audit/1")
        self.assertTrue(audit["evidence"]["toc"])
        json.dumps(audit)

    def test_onix_with_manual_conformance_and_certification(self):
        report = audit_epub_bytes(_zip_epub(GOOD_FILES), "out.epub")
        payload = build_onix_from_audit_report(
            report,
            manual={
                "epub_accessibility": "EPUB Accessibility 1.1",
                "wcag_version": "2.2",
                "wcag_level": "AA",
                "assessment_date": "20260131",
                "summary": "Resumen confirmado por el editor.",
                "reading_without_sight": True,
                "certification_url": "https://example.org/cert",
            },
        )
        profile = payload["profile"]
        codes = {item["code"] for item in profile["features"]}
        for code in ("04", "82", "85", "91", "00", "52", "93"):
            self.assertIn(code, codes)
        withheld = {item["code"] for item in profile["withheld"]}
        self.assertNotIn("04", withheld)
        self.assertNotIn("85", withheld)
        xml_text = payload["onix_xml"]
        self.assertIn(">04<", xml_text)
        self.assertIn(">85<", xml_text)
        self.assertIn("Resumen confirmado por el editor.", xml_text)
        self.assertTrue(profile.get("manual_conformance"))

    def test_onix_after_correction(self):
        result = fix_epub_bytes(
            _zip_epub(GOOD_FILES),
            "out.epub",
            confirmed=["dcterms:conformsTo"],
            now="2026-01-02T03:04:05Z",
        )
        self.assertTrue(result["changed"])
        self.assertIn("audit_after", result)
        after = result["audit_after"]
        self.assertEqual(after["schema"], "epub_audit/1")
        onix_after = build_onix_from_audit_report(after)
        codes = {item["code"] for item in onix_after["profile"]["features"]}
        self.assertIn("11", codes)
        self.assertIn("13", codes)

    def test_fix_report_csv(self):
        result = fix_epub_bytes(
            _zip_epub(BAD_FILES), "malo.epub", now="2026-01-02T03:04:05Z"
        )
        text = fix_report_to_csv(result["report"])
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertTrue(rows)
        types = {row["Tipo"] for row in rows}
        self.assertIn("cambio", types)
        self.assertIn("pendiente", types)
        changes = [row for row in rows if row["Tipo"] == "cambio"]
        self.assertTrue(
            any(row["Campo"] == "schema:accessibilitySummary" for row in changes)
        )
        pending = [row for row in rows if row["Tipo"] == "pendiente"]
        self.assertTrue(
            any(row["Hallazgo"] == "MISSING_CONFORMANCE" for row in pending)
        )


if __name__ == "__main__":
    unittest.main()
