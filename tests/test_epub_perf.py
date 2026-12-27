"""Prueba de rendimiento/estabilidad con un EPUB sintético grande."""

from __future__ import annotations

import io
import time
import unittest
import zipfile

from epub_audit_service import audit_epub_bytes
from epub_fix_service import fix_epub_bytes

MIMETYPE = "application/epub+zip"
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def _large_epub(doc_count: int = 40) -> bytes:
    manifest = []
    spine = []
    toc_items = []
    paragraphs = "".join(
        "<p>%s</p>" % ("Texto de prueba con contenido suficiente para el capítulo. " * 8)
        for _ in range(12)
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, MIMETYPE)
        zf.writestr("META-INF/container.xml", CONTAINER)
        for index in range(1, doc_count + 1):
            href = "chap%03d.xhtml" % index
            item_id = "chap%03d" % index
            manifest.append(
                '<item id="%s" href="%s" media-type="application/xhtml+xml"/>'
                % (item_id, href)
            )
            spine.append('<itemref idref="%s"/>' % item_id)
            toc_items.append(
                '<li><a href="%s">Capítulo %d</a></li>' % (href, index)
            )
            zf.writestr(
                "OEBPS/%s" % href,
                """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Capítulo %d</title></head>
<body><main><h1>Capítulo %d</h1>%s</main></body></html>
"""
                % (index, index, paragraphs),
            )
        nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head><title>Índice</title></head>
<body><main><nav epub:type="toc" aria-label="Índice"><ol>%s</ol></nav></main></body></html>
""" % "".join(toc_items)
        zf.writestr("OEBPS/nav.xhtml", nav)
        # Un id de navegación válido: el documento nav no está en el spine.
        manifest.append(
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        )
        opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:77777777-7777-7777-7777-777777777777</dc:identifier>
    <dc:title>Libro grande</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest>%s</manifest>
  <spine>%s</spine>
</package>
""" % ("".join(manifest), "".join(spine))
        zf.writestr("OEBPS/content.opf", opf)
    return buffer.getvalue()


class TestEpubPerformance(unittest.TestCase):
    def test_large_epub_audit_and_fix_complete_within_budget(self):
        data = _large_epub(40)
        started = time.perf_counter()
        report = audit_epub_bytes(data, "grande.epub")
        self.assertEqual(report["inventory"]["content"]["documents"], 41)
        self.assertEqual(report["inventory"]["spine_count"], 40)
        audit_elapsed = time.perf_counter() - started

        started = time.perf_counter()
        result = fix_epub_bytes(
            data,
            "grande.epub",
            confirmed=["dcterms:conformsTo"],
            now="2026-01-02T03:04:05Z",
        )
        fix_elapsed = time.perf_counter() - started
        self.assertTrue(result["changed"])
        self.assertTrue(result["epub_bytes"].startswith(b"PK"))
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])
        # Umbral generoso para detectar regresiones graves de rendimiento.
        self.assertLess(audit_elapsed, 60.0, "auditoría demasiado lenta")
        self.assertLess(fix_elapsed, 60.0, "corrección demasiado lenta")


if __name__ == "__main__":
    unittest.main()
