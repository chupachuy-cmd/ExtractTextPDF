"""Pruebas de las correcciones de contenido de bajo riesgo (fase 6)."""

from __future__ import annotations

import io
import unittest
import zipfile

from lxml import etree

from epub_audit_service import audit_epub_bytes
from epub_fix_service import (
    fix_epub_bytes,
    propose_metadata_fixes_bytes,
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
XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"

COMPLETE_METADATA = """
    <dc:identifier id="uid">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>
    <dc:title>Libro de prueba</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessMode">visual</meta>
    <meta property="schema:accessModeSufficient">textual,visual</meta>
    <meta property="schema:accessibilityFeature">readingOrder</meta>
    <meta property="schema:accessibilityFeature">structuralNavigation</meta>
    <meta property="schema:accessibilityFeature">tableOfContents</meta>
    <meta property="schema:accessibilityFeature">displayTransformability</meta>
    <meta property="schema:accessibilityHazard">none</meta>
    <meta property="schema:accessibilitySummary">Resumen existente.</meta>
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


def _opf(metadata: str, extra_manifest: str = "") -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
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
""" % (metadata, extra_manifest)


def _files(
    *,
    metadata: str = COMPLETE_METADATA,
    chapter: str,
    nav: str,
    extra_manifest: str = "",
    extra_files: dict[str, bytes | str] | None = None,
) -> dict[str, bytes | str]:
    files: dict[str, bytes | str] = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": _opf(metadata, extra_manifest),
        "OEBPS/nav.xhtml": nav,
        "OEBPS/chap1.xhtml": chapter,
        "OEBPS/img.png": PNG_1x1,
    }
    if extra_files:
        files.update(extra_files)
    return files


def _read(files: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(files)) as archive:
        return archive.read(name)


def _parse(files: bytes, name: str):
    return etree.fromstring(_read(files, name))


CHAPTER_MISSING = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head></head>
<body>
<h1>Capítulo de prueba</h1>
<p>Texto con contenido suficiente para el capítulo.</p>
<img src="img.png"/>
<section epub:type="rearnotes"><h2>Notas finales</h2><p>Notas finales.</p></section>
</body></html>
"""

NAV_MISSING = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Índice</title></head>
<body><nav epub:type="toc"><ol>
<li><a href="chap1.xhtml">Capítulo de prueba</a></li>
</ol></nav></body></html>
"""


class TestEpubContentFix(unittest.TestCase):
    def test_preview_lists_low_risk_content_proposals(self):
        data = _zip_epub(
            _files(chapter=CHAPTER_MISSING, nav=NAV_MISSING)
        )
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        self.assertFalse(preview["blocked"])
        content = [
            item for item in preview["proposals"] if item.get("category") == "content"
        ]
        kinds = {item["content_kind"] for item in content}
        self.assertIn("html_lang", kinds)
        self.assertIn("document_title", kinds)
        self.assertIn("main_landmark", kinds)
        self.assertIn("nav_name", kinds)
        self.assertIn("epub_type", kinds)
        self.assertIn("image_alt", kinds)
        self.assertTrue(all(not item["auto"] for item in content))
        image_alts = [item for item in content if item["content_kind"] == "image_alt"]
        self.assertEqual(len(image_alts), 1)
        self.assertTrue(image_alts[0]["editable_value"])
        self.assertEqual(image_alts[0]["value"], "")
        # El capítulo no tenía <title>, el nav sí: solo se propone en el capítulo.
        titles = [item for item in content if item["content_kind"] == "document_title"]
        self.assertEqual(len(titles), 1)
        self.assertEqual(titles[0]["href"], "chap1.xhtml")
        # Cada propuesta mecánica incluye un diff estimado antes/después.
        by_kind = {}
        for item in content:
            by_kind.setdefault(item["content_kind"], item)
        self.assertIn('lang="es"', by_kind["html_lang"]["preview_diff"])
        self.assertIn("@@", by_kind["html_lang"]["preview_diff"])
        self.assertIn("<main>", by_kind["main_landmark"]["preview_diff"])
        self.assertIn("Capítulo de prueba", by_kind["document_title"]["preview_diff"])

    def test_confirmed_content_fixes_apply_and_reaudit(self):
        data = _zip_epub(
            _files(chapter=CHAPTER_MISSING, nav=NAV_MISSING)
        )
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        content_keys = [
            item["key"]
            for item in preview["proposals"]
            if item.get("category") == "content"
            and item["content_kind"] != "image_alt"
        ]
        result = fix_epub_bytes(
            data,
            "libro.epub",
            confirmed=content_keys,
            now="2026-01-02T03:04:05Z",
        )
        self.assertTrue(result["changed"])
        output = result["epub_bytes"]

        chapter = _parse(output, "OEBPS/chap1.xhtml")
        html = chapter.xpath("//*[local-name()='html']")[0]
        self.assertEqual(html.get("lang"), "es")
        self.assertEqual(html.get("{http://www.w3.org/XML/1998/namespace}lang"), "es")
        self.assertEqual(
            chapter.xpath("string(//*[local-name()='head']/*[local-name()='title'])"),
            "Capítulo de prueba",
        )
        mains = chapter.xpath("//*[local-name()='main']")
        self.assertEqual(len(mains), 1)
        self.assertIn("h1", [etree.QName(el).localname for el in mains[0]])
        section = chapter.xpath("//*[local-name()='section']")[0]
        self.assertEqual(section.get("{%s}type" % EPUB_NS), "endnotes")
        # La imagen sin alt no se toca si no se da texto.
        img = chapter.xpath("//*[local-name()='img']")[0]
        self.assertIsNone(img.get("alt"))

        nav = _parse(output, "OEBPS/nav.xhtml")
        nav_el = nav.xpath("//*[local-name()='nav']")[0]
        self.assertEqual(nav_el.get("title"), "Índice")
        self.assertEqual(
            len(nav.xpath("//*[local-name()='main']")), 1
        )

        report = result["report"]
        pending_keys = {item["key"] for item in report["pending"]}
        self.assertTrue(any(key.startswith("content:img_alt:") for key in pending_keys))
        fields = {change["field"] for change in report["changes"]}
        self.assertIn("html lang (chap1.xhtml)", fields)
        self.assertIn("document title (chap1.xhtml)", fields)
        self.assertIn("landmark main (chap1.xhtml)", fields)
        self.assertIn("nav title (nav.xhtml)", fields)
        self.assertIn("epub:type (chap1.xhtml)", fields)
        self.assertIn("dcterms:modified", fields)

        after = audit_epub_bytes(output, "libro.corregido.epub")
        codes = {item["code"] for item in after["findings"]}
        for code in (
            "LANGUAGE_TAGGING",
            "DOCUMENT_TITLE",
            "LANDMARK_MAIN",
            "NAV_ACCESSIBLE_NAME",
            "EPUB_SEMANTICS",
        ):
            self.assertNotIn(code, codes)
        self.assertIn("IMG_ALT_MISSING", codes)
        self.assertEqual(report["verification"]["new_error_findings"], [])

        # Segundo paso: texto alternativo escrito por la persona.
        img_key = next(key for key in pending_keys if key.startswith("content:img_alt:"))
        second = fix_epub_bytes(
            output,
            "libro.corregido.epub",
            overrides={img_key: "Figura de prueba"},
            now="2026-01-03T00:00:00Z",
        )
        self.assertTrue(second["changed"])
        chapter2 = _parse(second["epub_bytes"], "OEBPS/chap1.xhtml")
        img2 = chapter2.xpath("//*[local-name()='img']")[0]
        self.assertEqual(img2.get("alt"), "Figura de prueba")
        second_fields = {change["field"] for change in second["report"]["changes"]}
        self.assertIn("img alt (chap1.xhtml)", second_fields)
        self.assertIn("schema:accessibilityFeature", second_fields)
        after2 = audit_epub_bytes(second["epub_bytes"], "libro.corregido.epub")
        codes2 = {item["code"] for item in after2["findings"]}
        self.assertNotIn("IMG_ALT_MISSING", codes2)
        self.assertNotIn("ALT_NOT_DECLARED", codes2)
        self.assertEqual(second["report"]["verification"]["new_error_findings"], [])

    def test_manual_language_override_enables_document_lang_fixes(self):
        metadata = COMPLETE_METADATA.replace(
            "    <dc:language>es</dc:language>\n", ""
        )
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Capítulo</title></head>
<body><main><h1>Capítulo</h1>
<p>1234.</p>
<img src="img.png" alt="Figura"/>
</main></body></html>
"""
        nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Índice</title></head>
<body><main><nav epub:type="toc" aria-label="Índice"><ol>
<li><a href="chap1.xhtml">Capítulo</a></li>
</ol></nav></main></body></html>
"""
        data = _zip_epub(_files(metadata=metadata, chapter=chapter, nav=nav))
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        pending_keys = {item["key"] for item in preview.get("pending") or []}
        self.assertIn("dc:language", pending_keys)
        # Sin idioma de libro no hay propuesta automática de lang en documentos.
        content_kinds = {
            item.get("content_kind")
            for item in preview.get("proposals") or []
            if item.get("category") == "content"
        }
        self.assertNotIn("html_lang", content_kinds)

        result = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={"dc:language": "en"},
            now="2026-01-02T03:04:05Z",
        )
        self.assertTrue(result["changed"])
        output = result["epub_bytes"]
        chapter_out = _parse(output, "OEBPS/chap1.xhtml")
        nav_out = _parse(output, "OEBPS/nav.xhtml")
        for root in (chapter_out, nav_out):
            html = root.xpath("//*[local-name()='html']")[0]
            self.assertEqual(html.get("lang"), "en")
            self.assertEqual(
                html.get("{http://www.w3.org/XML/1998/namespace}lang"), "en"
            )
        fields = {change["field"] for change in result["report"]["changes"]}
        self.assertIn("dc:language", fields)
        self.assertIn("html lang (chap1.xhtml)", fields)
        self.assertIn("html lang (nav.xhtml)", fields)
        pending_keys_after = {item["key"] for item in result["report"]["pending"]}
        self.assertNotIn("content:lang:chap1.xhtml", pending_keys_after)
        self.assertNotIn("content:lang:nav.xhtml", pending_keys_after)
        after = audit_epub_bytes(output, "libro.corregido.epub")
        codes = {item["code"] for item in after["findings"]}
        self.assertNotIn("MISSING_LANGUAGE", codes)
        self.assertNotIn("LANGUAGE_TAGGING", codes)
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

    def test_existing_alt_can_be_edited_only_when_requested(self):
        chapter = CHAPTER_MISSING.replace(
            '<img src="img.png"/>', '<img src="img.png" alt="Figura original"/>'
        )
        metadata = COMPLETE_METADATA + (
            '    <meta property="schema:accessibilityFeature">alternativeText</meta>\n'
        )
        data = _zip_epub(
            _files(metadata=metadata, chapter=chapter, nav=NAV_MISSING)
        )
        default_preview = propose_metadata_fixes_bytes(data, "libro.epub")
        self.assertFalse(
            any(
                item.get("content_kind") == "image_alt"
                for item in default_preview["proposals"]
            )
        )
        preview = propose_metadata_fixes_bytes(
            data, "libro.epub", include_existing_alt=True
        )
        alt_proposals = [
            item
            for item in preview["proposals"]
            if item.get("content_kind") == "image_alt"
        ]
        self.assertEqual(len(alt_proposals), 1)
        alt = alt_proposals[0]
        self.assertTrue(alt["is_existing"])
        self.assertEqual(alt["current_value"], "Figura original")
        self.assertEqual(alt["key"], "content:img_alt:chap1.xhtml:1")

        result = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={alt["key"]: "Figura nueva"},
            now="2026-01-02T03:04:05Z",
        )
        self.assertTrue(result["changed"])
        chapter_out = _parse(result["epub_bytes"], "OEBPS/chap1.xhtml")
        img = chapter_out.xpath("//*[local-name()='img']")[0]
        self.assertEqual(img.get("alt"), "Figura nueva")
        changes = [
            change
            for change in result["report"]["changes"]
            if change["field"] == "img alt (chap1.xhtml)"
        ]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["before"], "Figura original")
        self.assertEqual(changes[0]["after"], "Figura nueva")
        pending_keys = {item["key"] for item in result["report"]["pending"]}
        self.assertNotIn(alt["key"], pending_keys)

        decorative = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={alt["key"]: ""},
            now="2026-01-02T03:04:05Z",
        )
        chapter_dec = _parse(decorative["epub_bytes"], "OEBPS/chap1.xhtml")
        img_dec = chapter_dec.xpath("//*[local-name()='img']")[0]
        self.assertEqual(img_dec.get("alt"), "")
        dec_changes = [
            change
            for change in decorative["report"]["changes"]
            if change["field"] == "img alt (chap1.xhtml)"
        ]
        self.assertIn("decorativa", dec_changes[0]["after"])

        # Mismo valor: no se registra cambio de alt ni queda pendiente.
        noop = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={alt["key"]: "Figura original"},
            now="2026-01-02T03:04:05Z",
        )
        noop_fields = {c["field"] for c in noop["report"]["changes"]}
        self.assertNotIn("img alt (chap1.xhtml)", noop_fields)
        noop_pending = {item["key"] for item in noop["report"]["pending"]}
        self.assertNotIn(alt["key"], noop_pending)

    def test_image_can_be_marked_decorative(self):
        data = _zip_epub(
            _files(chapter=CHAPTER_MISSING, nav=NAV_MISSING)
        )
        img_key = "content:img_alt:chap1.xhtml:1"
        result = fix_epub_bytes(
            data,
            "libro.epub",
            overrides={img_key: ""},
            now="2026-01-02T03:04:05Z",
        )
        self.assertTrue(result["changed"])
        chapter = _parse(result["epub_bytes"], "OEBPS/chap1.xhtml")
        img = chapter.xpath("//*[local-name()='img']")[0]
        self.assertEqual(img.get("alt"), "")
        changes = [
            change
            for change in result["report"]["changes"]
            if change["field"] == "img alt (chap1.xhtml)"
        ]
        self.assertEqual(len(changes), 1)
        self.assertIn("decorativa", changes[0]["after"])

    def test_markup_mathml_property_aria_cleanup_and_unsafe_pending(self):
        metadata = COMPLETE_METADATA + (
            '    <meta property="schema:accessibilityFeature">MathML</meta>\n'
        )
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Matemáticas</title></head>
<body><main>
<h1>Matemáticas</h1>
<p>Fórmula: <math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math></p>
<p role="bogus" aria-label=" ">Texto con rol inválido.</p>
<div role="widget button">Hola</div>
<ul><li epub:type="endnote">Nota final.</li></ul>
</main></body></html>
"""
        nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Índice</title></head>
<body><main><nav epub:type="toc" aria-label="Índice"><ol>
<li><a href="chap1.xhtml">Matemáticas</a></li>
</ol></nav></main></body></html>
"""
        data = _zip_epub(_files(metadata=metadata, chapter=chapter, nav=nav))
        preview = propose_metadata_fixes_bytes(data, "mate.epub")
        content = [
            item for item in preview["proposals"] if item.get("category") == "content"
        ]
        by_kind = {item["content_kind"]: item for item in content}
        self.assertIn("manifest_mathml", by_kind)
        self.assertIn("aria_cleanup", by_kind)
        manual = [
            item for item in preview["pending"] if item.get("kind") == "manual"
        ]
        self.assertTrue(
            any("endnote" in item["message"] and "epub:type" in item["message"] for item in manual)
        )
        keys = [by_kind["manifest_mathml"]["key"], by_kind["aria_cleanup"]["key"]]
        result = fix_epub_bytes(
            data, "mate.epub", confirmed=keys, now="2026-01-02T03:04:05Z"
        )
        output = result["epub_bytes"]
        opf = _parse(output, "OEBPS/content.opf")
        item = opf.xpath("//*[local-name()='item'][@id='chap1']")[0]
        self.assertIn("mathml", (item.get("properties") or "").split())
        chapter_out = _parse(output, "OEBPS/chap1.xhtml")
        bad_p = chapter_out.xpath("//*[local-name()='p']")[1]
        self.assertIsNone(bad_p.get("role"))
        self.assertIsNone(bad_p.get("aria-label"))
        div = chapter_out.xpath("//*[local-name()='div']")[0]
        self.assertEqual(div.get("role"), "button")
        # El endnote en <li> queda intacto y pendiente de revisión manual.
        li = chapter_out.xpath("//*[local-name()='li']")[0]
        self.assertEqual(li.get("{%s}type" % EPUB_NS), "endnote")
        pending_messages = " ".join(item["message"] for item in result["report"]["pending"])
        self.assertIn("endnote", pending_messages)
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])


if __name__ == "__main__":
    unittest.main()
