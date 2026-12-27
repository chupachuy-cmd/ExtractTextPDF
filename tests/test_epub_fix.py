"""Pruebas de la corrección de metadatos de EPUB (MVP ``epub_fix/1``)."""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

from epub_audit_service import audit_epub_bytes
from epub_fix_report import fix_report_to_markdown
from epub_fix_service import (
    EpubFixError,
    fix_epub_bytes,
    fix_epub_folder,
    fix_epub_path,
    propose_metadata_fixes_bytes,
    save_fixed_epub,
)
from epub_metadata_fix import (
    CONFORMS_TO_VALUE,
    MetadataFixError,
    apply_proposals,
    build_proposals,
)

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


def _opf(
    *,
    metadata: str,
    version: str = "3.0",
    unique_identifier: str | None = "uid",
    extra_manifest: str = "",
) -> str:
    uid_attr = (
        ' unique-identifier="%s"' % unique_identifier
        if unique_identifier is not None
        else ""
    )
    return """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="%s"%s>
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
%s
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="img.png" media-type="image/png"/>
%s
  </manifest>
  <spine><itemref idref="chap1"/></spine>
</package>
""" % (version, uid_attr, metadata, extra_manifest)


def _chapter(
    *,
    lang: str = ' lang="es" xml:lang="es"',
    title: str = "Capítulo 1",
    h1: str = "Capítulo uno",
    img: str = '<img src="img.png" alt="Figura"/>',
    extra: str = "",
) -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"%s>
<head><title>%s</title></head>
<body><main><h1>%s</h1>
<p>Texto de prueba con contenido suficiente para el capítulo.</p>
%s
%s
</main></body></html>
""" % (lang, title, h1, img, extra)


NAV = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Índice</title></head>
<body><nav epub:type="toc" aria-label="Índice"><ol>
<li><a href="chap1.xhtml">Capítulo 1</a></li>
</ol></nav></body></html>
"""


def _epub_files(
    *,
    metadata: str,
    chapter: str | None = None,
    extra_files: dict[str, bytes | str] | None = None,
    extra_manifest: str = "",
    version: str = "3.0",
    unique_identifier: str | None = "uid",
    nav: str = NAV,
) -> dict[str, bytes | str]:
    files: dict[str, bytes | str] = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": _opf(
            metadata=metadata,
            version=version,
            unique_identifier=unique_identifier,
            extra_manifest=extra_manifest,
        ),
        "OEBPS/nav.xhtml": nav,
        "OEBPS/chap1.xhtml": chapter if chapter is not None else _chapter(),
        "OEBPS/img.png": PNG_1x1,
    }
    if extra_files:
        files.update(extra_files)
    return files


def _read_opf(epub_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        return archive.read("OEBPS/content.opf").decode("utf-8")


def _entry_names(epub_bytes: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        return archive.namelist()


class TestEpubFixMetadata(unittest.TestCase):
    def test_fix_adds_missing_metadata_and_reaudits(self):
        data = _zip_epub(
            _epub_files(
                metadata=(
                    '    <meta name="calibre:series" content="Colección X"/>\n'
                )
            )
        )
        before = audit_epub_bytes(data, "libro.epub")
        before_codes = {item["code"] for item in before["findings"]}
        for code in (
            "MISSING_TITLE",
            "MISSING_LANGUAGE",
            "MISSING_IDENTIFIER",
            "MISSING_ACCESS_MODE",
            "MISSING_ACCESSIBILITY_FEATURE",
            "ACCESSIBILITY_HAZARD",
            "MISSING_ACCESSIBILITY_SUMMARY",
        ):
            self.assertIn(code, before_codes)

        result = fix_epub_bytes(
            data, "libro.epub", now="2026-01-02T03:04:05Z"
        )
        self.assertTrue(result["changed"])
        self.assertIsNotNone(result["epub_bytes"])
        self.assertEqual(result["epub_name"], "libro.corregido.epub")
        report = result["report"]
        self.assertEqual(report["schema"], "epub_fix/1")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(result["report"]["input"]["sha256"], hashlib.sha256(data).hexdigest())

        fields = {change["field"]: change for change in report["changes"]}
        self.assertEqual(fields["dc:title"]["after"], "Capítulo 1")
        self.assertEqual(fields["dc:language"]["after"], "es")
        self.assertEqual(fields["package xml:lang"]["after"], "es")
        self.assertEqual(fields["dcterms:modified"]["after"], "2026-01-02T03:04:05Z")
        self.assertTrue(fields["dc:identifier"]["after"].startswith("urn:uuid:"))
        self.assertIn("textual", fields["schema:accessMode"]["after"])
        self.assertIn("visual", fields["schema:accessMode"]["after"])
        self.assertIn("alternativeText", fields["schema:accessibilityFeature"]["after"])
        self.assertIn("readingOrder", fields["schema:accessibilityFeature"]["after"])
        self.assertEqual(fields["schema:accessibilityHazard"]["after"], "none")
        self.assertIn("Publicación EPUB", fields["schema:accessibilitySummary"]["after"])
        self.assertEqual(fields["schema:accessModeSufficient"]["after"], "textual")

        # ConformsTo nunca se aplica solo: queda pendiente.
        pending_keys = {item["key"] for item in report["pending"]}
        self.assertIn("dcterms:conformsTo", pending_keys)
        self.assertNotIn("dcterms:conformsTo", fields)

        output = result["epub_bytes"]
        opf_text = _read_opf(output)
        self.assertIn('property="schema:accessibilityHazard"', opf_text)
        self.assertIn('name="calibre:series"', opf_text)
        self.assertNotIn("dcterms:conformsTo", opf_text)

        # Empaquetado OCF: mimetype primero, sin comprimir y exacto.
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            infos = archive.infolist()
            self.assertEqual(infos[0].filename, "mimetype")
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")

        after = audit_epub_bytes(output, "libro.epub")
        after_codes = {item["code"] for item in after["findings"]}
        for code in (
            "MISSING_TITLE",
            "MISSING_LANGUAGE",
            "MISSING_IDENTIFIER",
            "MISSING_ACCESS_MODE",
            "MISSING_ACCESSIBILITY_FEATURE",
            "ACCESSIBILITY_HAZARD",
            "MISSING_ACCESSIBILITY_SUMMARY",
        ):
            self.assertNotIn(code, after_codes)
        self.assertEqual(report["verification"]["status"], after["status"])
        self.assertEqual(report["verification"]["new_error_findings"], [])
        self.assertIn("MISSING_TITLE", report["verification"]["resolved_codes"])

        markdown = fix_report_to_markdown(report)
        self.assertIn("# Corrección de metadatos EPUB", markdown)
        self.assertIn("dc:title", markdown)

    def test_fix_is_idempotent(self):
        data = _zip_epub(_epub_files(metadata=""))
        first = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        self.assertTrue(first["changed"])
        second = fix_epub_bytes(
            first["epub_bytes"], "libro.corregido.epub", now="2026-02-03T04:05:06Z"
        )
        self.assertFalse(second["changed"])
        self.assertIsNone(second["epub_bytes"])
        self.assertEqual(second["report"]["status"], "unchanged")
        self.assertEqual(second["report"]["changes"], [])

    def test_output_is_deterministic_with_fixed_now(self):
        data = _zip_epub(_epub_files(metadata=""))
        first = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        second = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        self.assertEqual(first["epub_bytes"], second["epub_bytes"])
        fields_first = {c["field"]: c["after"] for c in first["report"]["changes"]}
        fields_second = {c["field"]: c["after"] for c in second["report"]["changes"]}
        self.assertEqual(fields_first["dc:identifier"], fields_second["dc:identifier"])

    def test_preserves_existing_metadata_and_updates_modified_only_on_change(self):
        existing = (
            '    <dc:identifier id="uid">urn:isbn:9780000000001</dc:identifier>\n'
            '    <dc:identifier id="other">urn:uuid:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa</dc:identifier>\n'
            "    <dc:title>Título existente</dc:title>\n"
            "    <dc:language>es</dc:language>\n"
            "    <dc:rights>Derechos reservados</dc:rights>\n"
            '    <meta property="dcterms:modified">2025-05-05T00:00:00Z</meta>\n'
            '    <meta property="belongs-to-collection" id="col">Serie Z</meta>\n'
        )
        data = _zip_epub(_epub_files(metadata=existing))
        result = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        fields = {c["field"]: c for c in result["report"]["changes"]}
        self.assertNotIn("dc:title", fields)
        self.assertNotIn("dc:language", fields)
        self.assertNotIn("dc:identifier", fields)
        self.assertEqual(fields["dcterms:modified"]["before"], "2025-05-05T00:00:00Z")
        self.assertEqual(fields["dcterms:modified"]["after"], "2026-01-02T03:04:05Z")

        opf_text = _read_opf(result["epub_bytes"])
        self.assertEqual(opf_text.count("<dc:title>"), 1)
        self.assertIn("Título existente", opf_text)
        self.assertIn("urn:isbn:9780000000001", opf_text)
        self.assertIn("urn:uuid:aaaaaaaa", opf_text)
        self.assertIn("Derechos reservados", opf_text)
        self.assertIn("belongs-to-collection", opf_text)
        self.assertIn('unique-identifier="uid"', opf_text)

    def test_claim_conflicts_are_pending_and_claims_are_not_removed(self):
        metadata = (
            '    <dc:identifier id="uid">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>\n'
            "    <dc:title>Libro con carencias</dc:title>\n"
            "    <dc:language>es</dc:language>\n"
            '    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>\n'
            '    <meta property="schema:accessibilityFeature">alternativeText</meta>\n'
            '    <meta property="schema:accessibilityFeature">MathML</meta>\n'
            '    <meta property="schema:accessibilityHazard">none</meta>\n'
            '    <meta property="schema:accessMode">textual</meta>\n'
        )
        chapter = _chapter(img='<p><img src="img.png"/></p>')
        data = _zip_epub(_epub_files(metadata=metadata, chapter=chapter))
        result = fix_epub_bytes(data, "malo.epub", now="2026-01-02T03:04:05Z")
        pending = result["report"]["pending"]
        pending_codes = {item["finding_code"] for item in pending}
        self.assertIn("CLAIM_ALT_MISMATCH", pending_codes)
        self.assertIn("CLAIM_MATHML_MISMATCH", pending_codes)
        pending_conflicts = [item for item in pending if item["kind"] == "conflict"]
        self.assertTrue(pending_conflicts)
        for item in pending_conflicts:
            self.assertIn("remove_claim", item["options"])

        opf_text = _read_opf(result["epub_bytes"])
        self.assertIn('property="schema:accessibilityFeature">alternativeText<', opf_text)
        self.assertIn('property="schema:accessibilityFeature">MathML<', opf_text)
        # No se añade alternativeText/MathML como si estuvieran respaldados.
        self.assertEqual(opf_text.count(">alternativeText<"), 1)
        self.assertEqual(opf_text.count(">MathML<"), 1)
        # Y se avisa la falta de alt sin afirmar que el libro la resuelve.
        self.assertNotIn("texto alternativo en las imágenes", opf_text)

    def test_conforms_to_requires_confirmation_or_override(self):
        data = _zip_epub(_epub_files(metadata=""))
        confirmed = fix_epub_bytes(
            data,
            "libro.epub",
            confirmed=["dcterms:conformsTo"],
            now="2026-01-02T03:04:05Z",
        )
        fields = {c["field"]: c for c in confirmed["report"]["changes"]}
        self.assertEqual(fields["dcterms:conformsTo"]["after"], CONFORMS_TO_VALUE)
        self.assertEqual(fields["dcterms:conformsTo"]["origin"], "user_input")
        self.assertIn(CONFORMS_TO_VALUE, _read_opf(confirmed["epub_bytes"]))

        overridden = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={"dc:title": "Título puesto a mano", "dc:creator": "Autora Ejemplo"},
            now="2026-01-02T03:04:05Z",
        )
        fields = {c["field"]: c for c in overridden["report"]["changes"]}
        self.assertEqual(fields["dc:title"]["after"], "Título puesto a mano")
        self.assertEqual(fields["dc:title"]["origin"], "user_input")
        self.assertEqual(fields["dc:creator"]["after"], ["Autora Ejemplo"])
        opf_text = _read_opf(overridden["epub_bytes"])
        self.assertIn("Título puesto a mano", opf_text)
        self.assertIn("Autora Ejemplo", opf_text)
        self.assertNotIn("dcterms:conformsTo", opf_text)

    def test_hazard_with_media_requires_confirmation(self):
        data = _zip_epub(
            _epub_files(
                metadata="",
                extra_manifest='    <item id="v1" href="v.mp4" media-type="video/mp4"/>\n',
                extra_files={"OEBPS/v.mp4": b"fake"},
                chapter=_chapter(
                    extra='<video controls="controls" src="v.mp4"><track kind="captions" src="c.vtt"/></video>'
                ),
            )
        )
        result = fix_epub_bytes(data, "video.epub", now="2026-01-02T03:04:05Z")
        self.assertNotIn('property="schema:accessibilityHazard"', _read_opf(result["epub_bytes"]))
        hazard_pending = [
            item for item in result["report"]["pending"] if item["key"] == "schema:accessibilityHazard"
        ]
        self.assertEqual(len(hazard_pending), 1)
        self.assertEqual(hazard_pending[0]["kind"], "confirmation_required")

        confirmed = fix_epub_bytes(
            data,
            "video.epub",
            overrides={"schema:accessibilityHazard": "none"},
            now="2026-01-02T03:04:05Z",
        )
        self.assertIn(
            'property="schema:accessibilityHazard">none<',
            _read_opf(confirmed["epub_bytes"]),
        )

    def test_language_without_evidence_is_pending_until_overridden(self):
        chapter = _chapter(lang="", title="Chapter", h1="Chapter").replace(
            "Texto de prueba con contenido suficiente para el capítulo.", "1234."
        )
        nav = NAV.replace(' lang="es" xml:lang="es"', "")
        data = _zip_epub(_epub_files(metadata="", chapter=chapter, nav=nav))
        result = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        fields = {c["field"]: c for c in result["report"]["changes"]}
        self.assertNotIn("dc:language", fields)
        pending = [
            item for item in result["report"]["pending"] if item["key"] == "dc:language"
        ]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["kind"], "missing_evidence")
        self.assertNotIn("<dc:language>", _read_opf(result["epub_bytes"]))

        fixed = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={"dc:language": "en"},
            now="2026-01-02T03:04:05Z",
        )
        fields = {c["field"]: c for c in fixed["report"]["changes"]}
        self.assertEqual(fields["dc:language"]["after"], "en")
        self.assertIn("<dc:language>en</dc:language>", _read_opf(fixed["epub_bytes"]))

    def test_invalid_existing_language_is_replaced_with_evidence(self):
        data = _zip_epub(_epub_files(metadata="    <dc:language>españa raro</dc:language>\n"))
        result = fix_epub_bytes(data, "libro.epub", now="2026-01-02T03:04:05Z")
        fields = {c["field"]: c for c in result["report"]["changes"]}
        self.assertEqual(fields["dc:language"]["action"], "replace")
        self.assertEqual(fields["dc:language"]["after"], "es")
        self.assertIn("<dc:language>es</dc:language>", _read_opf(result["epub_bytes"]))

    def test_replace_fields_replaces_existing_values_explicitly(self):
        metadata = (
            '    <dc:identifier id="uid">urn:isbn:9780000000001</dc:identifier>\n'
            "    <dc:title>Título viejo</dc:title>\n"
            "    <dc:language>es</dc:language>\n"
            "    <dc:creator>Autora Antigua</dc:creator>\n"
            "    <dc:publisher>Editorial vieja</dc:publisher>\n"
            '    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>\n'
            '    <meta property="schema:accessibilityHazard">none</meta>\n'
            '    <meta property="schema:accessMode">textual</meta>\n'
            '    <meta property="schema:accessModeSufficient">textual</meta>\n'
            '    <meta property="schema:accessibilityFeature">readingOrder</meta>\n'
            '    <meta property="schema:accessibilityFeature">structuralNavigation</meta>\n'
            '    <meta property="schema:accessibilityFeature">tableOfContents</meta>\n'
            '    <meta property="schema:accessibilityFeature">displayTransformability</meta>\n'
            '    <meta property="schema:accessibilityFeature">alternativeText</meta>\n'
            '    <meta property="schema:accessibilitySummary">Resumen existente.</meta>\n'
        )
        data = _zip_epub(_epub_files(metadata=metadata))
        result = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={
                "dc:title": "Título nuevo",
                "dc:creator": ["Autora Nueva", "Autor Nuevo"],
                "dc:publisher": "Editorial nueva",
            },
            replace_fields=["dc:title", "dc:creator", "dc:publisher"],
            now="2026-01-02T03:04:05Z",
        )
        fields = {c["field"]: c for c in result["report"]["changes"]}
        self.assertEqual(fields["dc:creator"]["action"], "replace")
        self.assertEqual(fields["dc:creator"]["before"], ["Autora Antigua"])
        self.assertEqual(
            fields["dc:creator"]["after"], ["Autora Nueva", "Autor Nuevo"]
        )
        opf_text = _read_opf(result["epub_bytes"])
        self.assertEqual(opf_text.count("<dc:creator>"), 2)
        self.assertNotIn("Autora Antigua", opf_text)
        self.assertIn("Autora Nueva", opf_text)
        self.assertIn("Título nuevo", opf_text)
        self.assertNotIn("Título viejo", opf_text)
        self.assertIn("Editorial nueva", opf_text)
        self.assertNotIn("Editorial vieja", opf_text)

        # Sin replace_fields, un override de campo repetible se suma.
        additive = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={"dc:creator": ["Autora Extra"]},
            now="2026-01-02T03:04:05Z",
        )
        additive_fields = {c["field"]: c for c in additive["report"]["changes"]}
        self.assertEqual(additive_fields["dc:creator"]["action"], "add")
        self.assertIn("Autora Antigua", _read_opf(additive["epub_bytes"]))
        self.assertIn("Autora Extra", _read_opf(additive["epub_bytes"]))

    def test_preview_includes_unique_identifier_alignment(self):
        metadata = (
            '    <dc:identifier>urn:isbn:9780000000001</dc:identifier>\n'
            "    <dc:title>Libro</dc:title>\n"
            "    <dc:language>es</dc:language>\n"
            '    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>\n'
        )
        files = _epub_files(metadata=metadata, unique_identifier=None)
        preview = propose_metadata_fixes_bytes(_zip_epub(files), "libro.epub")
        proposals = {
            item["key"]: item for item in preview.get("proposals") or []
        }
        self.assertIn("package:unique-identifier", proposals)
        self.assertEqual(proposals["package:unique-identifier"]["value"], "pub-id")
        self.assertTrue(proposals["package:unique-identifier"]["auto"])
        self.assertIn("claims", preview)

    def test_verification_compares_epubcheck_errors_by_signature(self):
        from epub_fix_service import _build_verification

        before = {
            "status": "errors",
            "summary": {"errors": 1},
            "findings": [
                {
                    "code": "EPUBCHECK",
                    "severity": "error",
                    "file": "libro.epub",
                    "message": "EPUBCheck con problemas",
                }
            ],
            "epubcheck": {
                "available": True,
                "ok": False,
                "output": (
                    "ERROR(RSC-012): C:/tmp/aaa.epub/OEBPS/x.xhtml(1,2): "
                    "No se ha definido el identificador fragmentado.\n"
                ),
            },
        }
        after_same = {
            "status": "errors",
            "summary": {"errors": 1},
            "findings": [
                {
                    "code": "EPUBCHECK",
                    "severity": "error",
                    "file": "libro.corregido.epub",
                    "message": "EPUBCheck con problemas",
                }
            ],
            "epubcheck": {
                "available": True,
                "ok": False,
                "output": (
                    "ERROR(RSC-012): C:/tmp/bbb.epub/OEBPS/x.xhtml(1,2): "
                    "No se ha definido el identificador fragmentado.\n"
                ),
            },
        }
        verification = _build_verification(before, after_same, set())
        self.assertEqual(verification["new_error_findings"], [])
        self.assertEqual(verification["new_error_codes"], [])

        after_new = dict(after_same)
        after_new["epubcheck"] = {
            "available": True,
            "ok": False,
            "output": (
                "ERROR(RSC-005): C:/tmp/bbb.epub/OEBPS/toc.xhtml(7,53): "
                "Error al analizar el archivo.\n"
            ),
        }
        verification = _build_verification(before, after_new, set())
        self.assertEqual(len(verification["new_error_findings"]), 1)
        self.assertIn("RSC-005", verification["new_error_findings"][0])
        self.assertIn("EPUBCHECK", verification["new_error_codes"])

    def test_invalid_overrides_raise_before_output(self):
        data = _zip_epub(_epub_files(metadata=""))
        with self.assertRaises(EpubFixError):
            fix_epub_bytes(data, "libro.epub", overrides={"dc:language": "no es bcp47"})
        with self.assertRaises(EpubFixError):
            fix_epub_bytes(
                data,
                "libro.epub",
                overrides={"schema:accessibilityFeature": ["featureInventada"]},
            )
        with self.assertRaises(EpubFixError):
            fix_epub_bytes(data, "libro.epub", overrides={"schema:accessibilityHazard": "miedo"})
        with self.assertRaises(EpubFixError):
            fix_epub_bytes(data, "libro.epub", overrides={"campo:raro": "x"})

    def test_identifier_without_unique_attribute_gets_aligned(self):
        metadata = (
            '    <dc:identifier>urn:isbn:9780000000001</dc:identifier>\n'
            "    <dc:title>Libro</dc:title>\n"
            "    <dc:language>es</dc:language>\n"
            '    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>\n'
            '    <meta property="schema:accessibilityHazard">none</meta>\n'
            '    <meta property="schema:accessMode">textual</meta>\n'
            '    <meta property="schema:accessModeSufficient">textual</meta>\n'
            '    <meta property="schema:accessibilityFeature">readingOrder</meta>\n'
            '    <meta property="schema:accessibilityFeature">structuralNavigation</meta>\n'
            '    <meta property="schema:accessibilityFeature">tableOfContents</meta>\n'
            '    <meta property="schema:accessibilityFeature">displayTransformability</meta>\n'
            '    <meta property="schema:accessibilityFeature">alternativeText</meta>\n'
            '    <meta property="schema:accessibilitySummary">Resumen existente.</meta>\n'
        )
        files = _epub_files(metadata=metadata, unique_identifier=None)
        result = fix_epub_bytes(
            _zip_epub(files), "libro.epub", now="2026-01-02T03:04:05Z"
        )
        fields = {c["field"]: c for c in result["report"]["changes"]}
        self.assertIn("package:unique-identifier", fields)
        opf_text = _read_opf(result["epub_bytes"])
        self.assertIn('unique-identifier="pub-id"', opf_text)
        self.assertIn('id="pub-id"', opf_text)

    def test_drm_and_epub2_are_blocked(self):
        encryption = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://example.com/unknown-drm"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/chap1.xhtml"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>
"""
        drm_data = _zip_epub(
            _epub_files(metadata="", extra_files={"META-INF/encryption.xml": encryption})
        )
        with self.assertRaises(EpubFixError) as ctx:
            fix_epub_bytes(drm_data, "drm.epub")
        self.assertIn("DRM", str(ctx.exception))

        epub2 = _zip_epub(
            _epub_files(
                metadata=(
                    '    <dc:identifier id="uid">urn:uuid:22222222-2222-2222-2222-222222222222</dc:identifier>\n'
                    "    <dc:title>Viejo</dc:title>\n"
                    "    <dc:language>es</dc:language>\n"
                ),
                version="2.0",
            )
        )
        with self.assertRaises(EpubFixError) as ctx2:
            fix_epub_bytes(epub2, "viejo.epub")
        self.assertIn("EPUB 3", str(ctx2.exception))

    def test_original_file_and_folder_are_not_modified(self):
        data = _zip_epub(_epub_files(metadata=""))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "original.epub"
            source.write_bytes(data)
            original_hash = hashlib.sha256(source.read_bytes()).hexdigest()

            result = fix_epub_path(source, now="2026-01-02T03:04:05Z")
            self.assertTrue(result["changed"])
            self.assertEqual(
                hashlib.sha256(source.read_bytes()).hexdigest(), original_hash
            )

            saved = save_fixed_epub(result, tmp_path / "salida.epub")
            self.assertEqual(saved.name, "salida.epub")
            second_save = save_fixed_epub(result, tmp_path / "salida.epub")
            self.assertEqual(second_save.name, "salida (2).epub")

            # Carpeta expandida: se trabaja sobre copia temporal.
            folder = tmp_path / "expandido"
            folder.mkdir()
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                archive.extractall(folder)
            opf_before = (folder / "OEBPS" / "content.opf").read_bytes()
            folder_result = fix_epub_folder(folder, now="2026-01-02T03:04:05Z")
            self.assertTrue(folder_result["changed"])
            self.assertEqual((folder / "OEBPS" / "content.opf").read_bytes(), opf_before)
            self.assertEqual(folder_result["report"]["input"]["name"], "expandido")
            folder_again = fix_epub_folder(folder, now="2026-01-02T03:04:05Z")
            fields_a = {c["field"]: c["after"] for c in folder_result["report"]["changes"]}
            fields_b = {c["field"]: c["after"] for c in folder_again["report"]["changes"]}
            self.assertEqual(fields_a["dc:identifier"], fields_b["dc:identifier"])

    def test_apply_proposals_without_auto_fields_only_reports_unapplied(self):
        # Un OPF mínimo con propuesta no automática no debe aplicarse sin confirmar.
        root = etree.fromstring(
            b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
            b'unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            b'<dc:identifier id="uid">urn:uuid:33333333-3333-3333-3333-333333333333</dc:identifier>'
            b"<dc:title>T</dc:title><dc:language>es</dc:language>"
            b'<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
            b"</metadata><manifest/><spine/></package>"
        )
        inventory = {
            "metadata": {
                "title": "T",
                "language": "es",
                "identifier": "urn:uuid:33333333-3333-3333-3333-333333333333",
                "identifiers": ["urn:uuid:33333333-3333-3333-3333-333333333333"],
                "modified": "2026-01-01T00:00:00Z",
            },
            "claims": {},
            "content": {"documents": 0, "images": 0, "images_missing_alt": 0, "math": 0},
            "navigation": {},
            "package": {"layout": "reflowable"},
            "spine_count": 0,
        }
        built = build_proposals(inventory, source_name="t.epub")
        self.assertTrue(
            any(item["key"] == "dcterms:conformsTo" and not item["auto"] for item in built["proposals"])
        )
        applied = apply_proposals(root, built["proposals"], now="2026-01-02T03:04:05Z")
        fields = {item["field"] for item in applied["changes"]}
        self.assertNotIn("dcterms:conformsTo", fields)
        self.assertTrue(any(item["key"] == "dcterms:conformsTo" for item in applied["unapplied"]))
        with self.assertRaises(MetadataFixError):
            apply_proposals(root, built["proposals"], overrides={"dc:title": "   "})


if __name__ == "__main__":
    unittest.main()
