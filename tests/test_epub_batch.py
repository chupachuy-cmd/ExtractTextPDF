"""Pruebas del procesamiento por lotes de EPUB."""

from __future__ import annotations

import csv
import io
import json
import unittest
import zipfile

from epub_batch_service import (
    batch_summary_csv,
    batch_summary_rows,
    build_batch_zip,
    run_epub_batch,
)


def _zip_epub(files: dict[str, bytes | str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, "application/epub+zip")
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(name, content)
    return buffer.getvalue()


CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""
CHAPTER = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo</title></head>
<body><main><h1>Capítulo</h1><p>Texto de prueba.</p></main></body></html>
"""


def _epub3(metadata: str = "") -> bytes:
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>
    %s
  </metadata>
  <manifest>
    <item id="chap" href="chap.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="chap"/></spine>
</package>
""" % metadata
    return _zip_epub(
        {
            "META-INF/container.xml": CONTAINER,
            "OEBPS/content.opf": opf,
            "OEBPS/chap.xhtml": CHAPTER,
        }
    )


def _epub2() -> bytes:
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:22222222-2222-2222-2222-222222222222</dc:identifier>
    <dc:title>Libro EPUB 2</dc:title>
    <dc:language>es</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="chap" href="chap.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="chap"/></spine>
</package>
"""
    ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:22222222-2222-2222-2222-222222222222"/></head>
  <docTitle><text>Libro EPUB 2</text></docTitle>
  <navMap><navPoint id="n1" playOrder="1"><navLabel><text>Capítulo</text></navLabel>
  <content src="chap.xhtml"/></navPoint></navMap>
</ncx>"""
    return _zip_epub(
        {
            "META-INF/container.xml": CONTAINER,
            "OEBPS/content.opf": opf,
            "OEBPS/toc.ncx": ncx,
            "OEBPS/chap.xhtml": CHAPTER,
        }
    )


class TestEpubBatch(unittest.TestCase):
    def test_batch_audit_continues_after_error_and_builds_artifacts(self):
        result = run_epub_batch(
            "audit",
            [
                {"name": "bueno.epub", "data": _epub3()},
                {"name": "roto.epub", "data": b"no es un epub"},
            ],
        )
        self.assertEqual(result["schema"], "epub_batch/1")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertTrue(result["items"][0]["ok"])
        self.assertFalse(result["items"][1]["ok"])
        self.assertIn("ZIP/EPUB", result["items"][1]["error"])
        rows = batch_summary_rows(result)
        self.assertEqual(rows[0]["Archivo"], "bueno.epub")
        self.assertEqual(rows[1]["Estado"], "error")
        csv_rows = list(csv.DictReader(io.StringIO(batch_summary_csv(result))))
        self.assertEqual(len(csv_rows), 2)
        with zipfile.ZipFile(io.BytesIO(build_batch_zip(result))) as archive:
            self.assertEqual(archive.namelist(), ["bueno_auditoria.json"])
            report = json.loads(archive.read("bueno_auditoria.json"))
            self.assertEqual(report["schema"], "epub_audit/1")

    def test_batch_fix_produces_corrected_epubs_and_reports(self):
        result = run_epub_batch(
            "fix",
            [
                {"name": "carencias.epub", "data": _epub3()},
                {"name": "ya.epub", "data": _epub3(
                    '<dc:title>Libro</dc:title><dc:language>es</dc:language>'
                    '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
                )},
            ],
        )
        self.assertEqual(result["ok"], 2)
        self.assertTrue(result["items"][0]["ok"])
        self.assertTrue(result["items"][0]["epub_name"].endswith(".corregido.epub"))
        self.assertGreater(result["items"][0]["changes"], 0)
        names = []
        with zipfile.ZipFile(io.BytesIO(build_batch_zip(result))) as archive:
            names = archive.namelist()
            self.assertIn("carencias.corregido.epub", names)
            self.assertIn("carencias_correccion.json", names)
            self.assertTrue(archive.read("carencias.corregido.epub").startswith(b"PK"))

    def test_batch_convert_processes_epub2_and_reports_epub3_as_error(self):
        result = run_epub_batch(
            "convert",
            [
                {"name": "viejo.epub", "data": _epub2()},
                {"name": "nuevo.epub", "data": _epub3()},
            ],
        )
        self.assertTrue(result["items"][0]["ok"])
        self.assertEqual(result["items"][0]["epub_name"], "viejo.epub3.epub")
        self.assertFalse(result["items"][1]["ok"])
        self.assertIn("EPUB 3", result["items"][1]["error"])
        with zipfile.ZipFile(io.BytesIO(build_batch_zip(result))) as archive:
            self.assertIn("viejo.epub3.epub", archive.namelist())
            self.assertIn("viejo_conversion.json", archive.namelist())
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["failed"], 1)

    def test_batch_unique_artifact_names_and_invalid_action(self):
        result = run_epub_batch(
            "audit",
            [
                {"name": "uno.epub", "data": _epub3()},
                {"name": "dos.epub", "data": _epub3()},
            ],
        )
        zip_bytes = build_batch_zip(result)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            names = archive.namelist()
        self.assertEqual(len(names), 2)
        with self.assertRaises(ValueError):
            run_epub_batch("borrar", [{"name": "x.epub", "data": _epub3()}])


if __name__ == "__main__":
    unittest.main()
