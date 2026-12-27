"""Pruebas de la auditoría de EPUB existentes."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from epub_audit_loader import (
    EpubLoadError,
    cleanup_loaded,
    load_epub_bytes,
)
from epub_audit_report import audit_report_to_markdown
from epub_validate import EpubCheckResult
from epub_audit_service import (
    audit_epub_bytes,
    audit_epub_folder,
    audit_epub_path,
)
from epub_builder import analyze_folder, build_book

MIMETYPE = "application/epub+zip"
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

PNG_1x1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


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


def _write_source(root: Path) -> Path:
    source = root / "source"
    (source / "image").mkdir(parents=True)
    (source / "styles.css").write_text("body{font-family:serif;}\n", encoding="utf-8")
    (source / "index.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>Capítulo</title></head><body><main><article><h1>Capítulo</h1>"
        "<p>Texto de prueba.</p></article></main></body></html>",
        encoding="utf-8",
    )
    (source / "toc.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><title>Índice</title></head>'
        '<body><main><h1>Índice</h1><nav aria-label="Índice"><ol>'
        '<li><a href="index.html">Capítulo</a></li></ol></nav></main></body></html>',
        encoding="utf-8",
    )
    return source


def _bad_epub3_files() -> dict[str, bytes | str]:
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Capítulo 1</title></head>
<body><main>
<h1>Capítulo 1</h1>
<h3>Salto de nivel</h3>
<p><img src="img.png"/></p>
<table><tr><td>Dato</td></tr></table>
<p><a href="#nota">*</a></p>
</main></body></html>
"""
    nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Índice</title></head>
<body><nav epub:type="toc" aria-label="Índice"><ol>
<li><a href="chap1.xhtml">Capítulo 1</a></li>
</ol></nav></body></html>
"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>
    <dc:title>Libro con carencias</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessibilityFeature">alternativeText</meta>
    <meta property="schema:accessibilityFeature">MathML</meta>
    <meta property="schema:accessibilityHazard">none</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="img.png" media-type="image/png"/>
  </manifest>
  <spine><itemref idref="chap1"/></spine>
</package>
"""
    return {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": opf,
        "OEBPS/nav.xhtml": nav,
        "OEBPS/chap1.xhtml": chapter,
        "OEBPS/img.png": PNG_1x1,
    }


def _epub2_files() -> dict[str, bytes | str]:
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo</title></head>
<body><h1>Capítulo</h1><p>Texto.</p></body></html>
"""
    ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="urn:uuid:22222222-2222-2222-2222-222222222222"/></head>
<docTitle><text>Libro EPUB 2</text></docTitle>
<navMap><navPoint id="n1" playOrder="1"><navLabel><text>Capítulo</text></navLabel>
<content src="chap1.xhtml"/></navPoint></navMap>
</ncx>
"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:22222222-2222-2222-2222-222222222222</dc:identifier>
    <dc:title>Libro EPUB 2</dc:title>
    <dc:language>es</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="chap1"/></spine>
</package>
"""
    encryption = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://example.com/unknown-drm"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/chap1.xhtml"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>
"""
    return {
        "META-INF/container.xml": CONTAINER,
        "META-INF/encryption.xml": encryption,
        "OEBPS/content.opf": opf,
        "OEBPS/chap1.xhtml": chapter,
        "OEBPS/toc.ncx": ncx,
    }


class TestEpubAudit(unittest.TestCase):
    def test_generated_accessible_epub_audits_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = _write_source(tmp_path)
            book = analyze_folder(source)
            _folder, epub_path, _issues = build_book(
                book,
                tmp_path / "out_epub",
                tmp_path / "out.epub",
                overwrite=True,
            )
            report = audit_epub_bytes(epub_path.read_bytes(), "out.epub")
            self.assertEqual(report["schema"], "epub_audit/1")
            self.assertEqual(report["container"]["version"], "3.0")
            self.assertEqual(report["input"]["name"], "out.epub")
            self.assertEqual(report["summary"]["errors"], 0)
            self.assertEqual(report["summary"]["blockers"], 0)
            self.assertIn(report["status"], ("ok", "warnings"))
            inventory = report["inventory"]
            self.assertEqual(inventory["package"]["version"], "3.0")
            self.assertTrue(inventory["metadata"]["title"])
            self.assertTrue(inventory["navigation"]["toc"])
            self.assertGreaterEqual(inventory["spine_count"], 1)
            checklist = {item["id"]: item for item in report["checklist"]}
            self.assertEqual(checklist["discovery_metadata"]["status"], "presente")
            self.assertEqual(checklist["toc"]["status"], "presente")
            self.assertEqual(checklist["manual_review"]["status"], "no_verificable")
            markdown = audit_report_to_markdown(report)
            self.assertIn("# Auditoría de EPUB", markdown)
            self.assertIn("Checklist", markdown)

            # Ruta y carpeta producen el mismo resultado básico.
            by_path = audit_epub_path(epub_path)
            self.assertEqual(by_path["status"], report["status"])
            by_folder = audit_epub_folder(_folder)
            self.assertEqual(by_folder["input"]["kind"], "folder")
            self.assertEqual(by_folder["status"], report["status"])

    def test_bad_epub_reports_missing_and_mismatches(self):
        report = audit_epub_bytes(_zip_epub(_bad_epub3_files()), "malo.epub")
        codes = {item["code"] for item in report["findings"]}
        self.assertIn("IMG_ALT_MISSING", codes)
        self.assertIn("TABLE_ACCESSIBILITY", codes)
        self.assertIn("LINK_PURPOSE", codes)
        self.assertIn("HEADING_STRUCTURE", codes)
        self.assertIn("CLAIM_ALT_MISMATCH", codes)
        self.assertIn("CLAIM_MATHML_MISMATCH", codes)
        self.assertIn("MISSING_ACCESSIBILITY_SUMMARY", codes)
        self.assertEqual(report["status"], "errors")

        inventory = report["inventory"]
        self.assertEqual(inventory["content"]["images"], 1)
        self.assertEqual(inventory["content"]["images_missing_alt"], 1)
        self.assertIn("MathML", inventory["claims"]["accessibility_features"])
        checklist = {item["id"]: item for item in report["checklist"]}
        self.assertEqual(checklist["images_alt"]["status"], "ausente")
        self.assertEqual(checklist["mathml"]["status"], "ausente")
        self.assertEqual(checklist["discovery_metadata"]["status"], "parcial")
        # Los hallazgos tienen criterio y sugerencia.
        for finding in report["findings"]:
            self.assertTrue(finding["criterion"])
            self.assertTrue(finding["fix_hint"])

    def test_epub2_and_drm_do_not_break_audit(self):
        report = audit_epub_bytes(_zip_epub(_epub2_files()), "viejo.epub")
        codes = {item["code"] for item in report["findings"]}
        self.assertIn("EPUB_VERSION_NOT_3", codes)
        self.assertIn("DRM_PROTECTED", codes)
        self.assertTrue(report["container"]["encrypted"])
        self.assertTrue(report["container"]["drm_detected"])
        self.assertEqual(report["status"], "errors")
        self.assertTrue(any(item["severity"] == "blocker" for item in report["findings"]))
        inventory = report["inventory"]
        self.assertFalse(inventory["package"]["is_epub3"])
        self.assertTrue(inventory["navigation"]["toc"])
        self.assertEqual(inventory["navigation"]["toc_source"], "ncx")
        self.assertTrue(any("no declara versión 3" in item for item in report["limitations"]))

    def test_invalid_zip_raises_load_error(self):
        with self.assertRaises(EpubLoadError):
            audit_epub_bytes(b"esto no es un epub", "roto.epub")

    def test_safe_zip_rejects_path_traversal(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("../evil.txt", "x")
        with self.assertRaises(EpubLoadError):
            audit_epub_bytes(buffer.getvalue(), "malicioso.epub")

    def test_missing_container_is_reported_without_crashing(self):
        files = _bad_epub3_files()
        del files["META-INF/container.xml"]
        report = audit_epub_bytes(_zip_epub(files), "sin-container.epub")
        notes = [
            item for item in report["findings"] if item["code"] == "CONTAINER_NOTE"
        ]
        self.assertTrue(
            any("container.xml" in item["message"] for item in notes), notes
        )

    def test_malformed_opf_raises_load_error(self):
        files = _bad_epub3_files()
        files["OEBPS/content.opf"] = "<package"
        with self.assertRaises(EpubLoadError):
            audit_epub_bytes(_zip_epub(files), "opf-roto.epub")

    def test_font_obfuscation_encryption_is_not_drm(self):
        files = _bad_epub3_files()
        files["META-INF/encryption.xml"] = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/font/a.ttf"/></enc:CipherData>
  </enc:EncryptedData>
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://ns.adobe.com/pdf/enc#RC"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/font/b.otf"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>
"""
        loaded = load_epub_bytes(_zip_epub(files), "fuentes.epub")
        try:
            self.assertTrue(loaded.encrypted)
            self.assertFalse(loaded.drm_detected)
            self.assertEqual(len(loaded.encryption_entries), 2)
            for entry in loaded.encryption_entries:
                self.assertTrue(entry["font_obfuscation"])
                self.assertTrue(entry["algorithm"])
        finally:
            cleanup_loaded(loaded)
        report = audit_epub_bytes(_zip_epub(files), "fuentes.epub")
        codes = {item["code"] for item in report["findings"]}
        self.assertIn("ENCRYPTED_RESOURCES", codes)
        self.assertNotIn("DRM_PROTECTED", codes)

    def test_epubcheck_unavailable_adds_limitation(self):
        unavailable = EpubCheckResult(
            available=False,
            ok=False,
            returncode=None,
            output="No se encontró epubcheck.jar.",
            command="java",
        )
        with patch("epub_audit_rules.run_epubcheck", return_value=unavailable):
            report = audit_epub_bytes(
                _zip_epub(_epub2_files()), "viejo.epub", run_epubcheck=True
            )
        self.assertFalse(report["epubcheck"]["available"])
        self.assertTrue(
            any(
                "EPUBCheck no disponible" in item
                for item in report["limitations"]
            )
        )

    def test_loaded_epub_cleanup_removes_temp_files(self):
        loaded = load_epub_bytes(_zip_epub(_epub2_files()), "viejo.epub")
        temp_root = loaded.temp_root
        temp_epub = loaded.epub_path
        assert temp_root is not None and temp_epub is not None
        self.assertTrue(temp_root.exists())
        self.assertTrue(temp_epub.exists())
        cleanup_loaded(loaded)
        self.assertFalse(temp_root.exists())
        self.assertFalse(temp_epub.exists())


if __name__ == "__main__":
    unittest.main()
