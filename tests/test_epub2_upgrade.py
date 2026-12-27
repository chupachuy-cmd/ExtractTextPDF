"""Pruebas de la conversión estructural EPUB 2.x → EPUB 3."""

from __future__ import annotations

import hashlib
import io
import unittest
import zipfile

from lxml import etree

from epub2_upgrade import (
    EpubUpgradeError,
    save_upgraded_epub,
    upgrade_epub2_bytes,
)
from epub_audit_service import audit_epub_bytes

MIMETYPE = "application/epub+zip"
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""
XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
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


def _epub2_files(*, with_cover: bool = True) -> dict[str, bytes | str]:
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:identifier id="uid" opf:scheme="UUID">urn:uuid:22222222-2222-2222-2222-222222222222</dc:identifier>
    <dc:title>Libro EPUB 2</dc:title>
    <dc:language>es</dc:language>
    <dc:creator opf:role="aut">Autora Ejemplo</dc:creator>
    <meta name="cover" content="cover-img"/>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="chap2" href="sub/chap2.xhtml" media-type="application/xhtml+xml"/>
    <item id="cover-img" href="cover.png" media-type="image/png"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="chap1"/>
    <itemref idref="chap2"/>
  </spine>
  <guide>
    <reference type="cover" title="Portada" href="chap1.xhtml"/>
    <reference type="text" title="Inicio" href="chap1.xhtml"/>
  </guide>
</package>
"""
    ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:22222222-2222-2222-2222-222222222222"/></head>
  <docTitle><text>Libro EPUB 2</text></docTitle>
  <navMap>
    <navPoint id="n1" playOrder="1">
      <navLabel><text>Capítulo 1</text></navLabel>
      <content src="chap1.xhtml"/>
      <navPoint id="n1-1" playOrder="2">
        <navLabel><text>Sección 1.1</text></navLabel>
        <content src="chap1.xhtml#s1"/>
      </navPoint>
    </navPoint>
    <navPoint id="n2" playOrder="3">
      <navLabel><text>Capítulo 2</text></navLabel>
      <content src="sub/chap2.xhtml"/>
    </navPoint>
  </navMap>
  <pageList>
    <pageTarget id="p1" type="normal" value="1">
      <navLabel><text>1</text></navLabel>
      <content src="chap1.xhtml"/>
    </pageTarget>
    <pageTarget id="p2" type="normal" value="2">
      <navLabel><text>2</text></navLabel>
      <content src="sub/chap2.xhtml"/>
    </pageTarget>
  </pageList>
</ncx>
"""
    chapter1 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo 1</title></head>
<body><h1>Capítulo 1</h1><p>Texto del capítulo 1.</p>
<h2 id="s1">Sección 1.1</h2><p>Más texto.</p></body></html>
"""
    chapter2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo 2</title></head>
<body><h1>Capítulo 2</h1><p>Texto del capítulo 2.</p></body></html>
"""
    files: dict[str, bytes | str] = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": opf,
        "OEBPS/toc.ncx": ncx,
        "OEBPS/chap1.xhtml": chapter1,
        "OEBPS/sub/chap2.xhtml": chapter2,
    }
    if with_cover:
        files["OEBPS/cover.png"] = PNG_1x1
    return files


def _unzip(epub_bytes: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        return archive.read(name)


class TestEpub2Upgrade(unittest.TestCase):
    def test_upgrade_generates_epub3_with_nav_and_cover_property(self):
        data = _zip_epub(_epub2_files())
        result = upgrade_epub2_bytes(data, "viejo.epub", now="2026-01-02T03:04:05Z")
        self.assertTrue(result["changed"])
        self.assertEqual(result["epub_name"], "viejo.epub3.epub")
        report = result["report"]
        self.assertEqual(report["schema"], "epub2_upgrade/1")
        self.assertEqual(report["input"]["epub_version"], "2.0")
        self.assertEqual(report["output"]["name"], "viejo.epub3.epub")
        fields = {change["field"] for change in report["changes"]}
        self.assertIn("package version", fields)
        self.assertIn("dcterms:modified", fields)
        self.assertIn("navigation document", fields)
        self.assertIn("manifest properties (cover)", fields)
        self.assertIn("guide", fields)
        self.assertIn("pageBreakSource", fields)

        output = result["epub_bytes"]
        opf = etree.fromstring(_unzip(output, "OEBPS/content.opf"))
        self.assertEqual(opf.get("version"), "3.0")
        self.assertEqual(opf.get(XML_LANG), "es")
        self.assertEqual(opf.xpath("string(//*[local-name()='meta'][@property='dcterms:modified'])"), "2026-01-02T03:04:05Z")
        self.assertEqual(
            opf.xpath("string(//*[local-name()='meta'][@property='pageBreakSource'])"),
            "none",
        )
        nav_item = opf.xpath("//*[local-name()='item'][@properties='nav']")
        self.assertEqual(len(nav_item), 1)
        nav_href = nav_item[0].get("href")
        self.assertEqual(nav_href, "nav.xhtml")
        cover = opf.xpath("//*[local-name()='item'][@id='cover-img']")[0]
        self.assertIn("cover-image", (cover.get("properties") or "").split())
        self.assertFalse(opf.xpath("//*[local-name()='meta'][@name='cover']"))
        self.assertFalse(opf.xpath("//*[local-name()='guide']"))

        nav = etree.fromstring(_unzip(output, "OEBPS/" + nav_href))
        html = nav.xpath("//*[local-name()='html']")[0]
        self.assertEqual(html.get("lang"), "es")
        self.assertEqual(html.get(XML_LANG), "es")
        nav_el = nav.xpath("//*[local-name()='nav'][@*[local-name()='type']='toc']")[0]
        links = [(a.get("href"), "".join(a.itertext())) for a in nav_el.xpath(".//*[local-name()='a']")]
        self.assertEqual(
            links,
            [
                ("chap1.xhtml", "Capítulo 1"),
                ("chap1.xhtml#s1", "Sección 1.1"),
                ("sub/chap2.xhtml", "Capítulo 2"),
            ],
        )
        landmarks = nav.xpath("//*[local-name()='nav'][@*[local-name()='type']='landmarks']")
        self.assertEqual(len(landmarks), 1)
        lm_links = [
            (a.get("href"), a.get("{%s}type" % EPUB_NS))
            for a in landmarks[0].xpath(".//*[local-name()='a']")
        ]
        self.assertIn(("chap1.xhtml", "cover"), lm_links)
        self.assertIn(("chap1.xhtml", "bodymatter"), lm_links)

        page_list = nav.xpath(
            "//*[local-name()='nav'][@*[local-name()='type']='page-list']"
        )
        self.assertEqual(len(page_list), 1)
        page_links = [
            (a.get("href"), "".join(a.itertext()))
            for a in page_list[0].xpath(".//*[local-name()='a']")
        ]
        self.assertEqual(
            page_links,
            [("chap1.xhtml", "1"), ("sub/chap2.xhtml", "2")],
        )

        # Empaquetado OCF y auditoría del resultado.
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            first = archive.infolist()[0]
            self.assertEqual(first.filename, "mimetype")
            self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
        after = audit_epub_bytes(output, "viejo.epub3.epub")
        self.assertEqual(after["container"]["version"], "3.0")
        codes = {item["code"] for item in after["findings"]}
        self.assertNotIn("EPUB_VERSION_NOT_3", codes)
        self.assertTrue(after["inventory"]["navigation"]["toc"])
        self.assertEqual(after["inventory"]["navigation"]["toc_source"], "nav")
        self.assertEqual(result["audit_after"]["container"]["version"], "3.0")
        # El original no se modifica.
        self.assertEqual(hashlib.sha256(data).hexdigest(), report["input"]["sha256"])

    def test_upgrade_falls_back_to_spine_when_ncx_missing(self):
        files = _epub2_files(with_cover=False)
        files["OEBPS/content.opf"] = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:33333333-3333-3333-3333-333333333333</dc:identifier>
    <dc:title>Sin NCX</dc:title>
    <dc:language>es</dc:language>
  </metadata>
  <manifest>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="chap2" href="sub/chap2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="chap1"/><itemref idref="chap2"/></spine>
</package>
"""
        del files["OEBPS/toc.ncx"]
        data = _zip_epub(files)
        result = upgrade_epub2_bytes(data, "sinncx.epub", now="2026-01-02T03:04:05Z")
        nav = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/nav.xhtml"))
        links = [
            (a.get("href"), "".join(a.itertext()))
            for a in nav.xpath("//*[local-name()='nav']//*[local-name()='a']")
        ]
        self.assertEqual(
            links,
            [("chap1.xhtml", "Capítulo 1"), ("sub/chap2.xhtml", "Capítulo 2")],
        )

    def test_upgrade_rejects_epub3_and_drm_and_is_deterministic(self):
        files = _epub2_files()
        data = _zip_epub(files)
        first = upgrade_epub2_bytes(data, "viejo.epub", now="2026-01-02T03:04:05Z")
        second = upgrade_epub2_bytes(data, "viejo.epub", now="2026-01-02T03:04:05Z")
        self.assertEqual(first["epub_bytes"], second["epub_bytes"])

        good = first["epub_bytes"]
        with self.assertRaises(EpubUpgradeError) as ctx:
            upgrade_epub2_bytes(good, "ya.epub")
        self.assertIn("EPUB 3", str(ctx.exception))

        encryption = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://example.com/unknown-drm"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/chap1.xhtml"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>
"""
        drm_files = dict(files)
        drm_files["META-INF/encryption.xml"] = encryption
        with self.assertRaises(EpubUpgradeError) as ctx2:
            upgrade_epub2_bytes(_zip_epub(drm_files), "drm.epub")
        self.assertIn("DRM", str(ctx2.exception))

    def test_upgrade_then_fix_passes_real_epubcheck_and_ace_if_available(self):
        import tempfile
        from pathlib import Path

        from ace_validate import find_ace_executable
        from epub_fix_service import fix_epub_bytes
        from epub_validate import find_epubcheck_jar

        jar = find_epubcheck_jar()
        ace = find_ace_executable()
        if not jar or not ace:
            self.skipTest("EPUBCheck o Ace by DAISY no disponibles")
        data = _zip_epub(_epub2_files())
        upgraded = upgrade_epub2_bytes(
            data,
            "viejo.epub",
            now="2026-01-02T03:04:05Z",
            run_epubcheck=True,
            epubcheck_jar=str(jar),
            run_ace=True,
            ace_path=str(ace),
            epubcheck_timeout=120,
            ace_timeout=120,
        )
        after_upgrade = upgraded["audit_after"]
        self.assertTrue(after_upgrade["epubcheck"]["available"])
        self.assertTrue(after_upgrade["epubcheck"]["ok"], after_upgrade["epubcheck"]["output"])
        self.assertTrue(after_upgrade["ace"]["available"])
        self.assertTrue(after_upgrade["ace"]["report_found"])
        self.assertGreater(after_upgrade["ace"]["counts"]["total"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "viejo.epub3.epub"
            target.write_bytes(upgraded["epub_bytes"])
            fixed = fix_epub_bytes(
                upgraded["epub_bytes"],
                "viejo.epub3.epub",
                confirmed=["dcterms:conformsTo"],
                now="2026-01-03T00:00:00Z",
                run_epubcheck=True,
                epubcheck_jar=str(jar),
                run_ace=True,
                ace_path=str(ace),
                epubcheck_timeout=120,
                ace_timeout=120,
            )
        self.assertTrue(fixed["changed"])
        after_fix = fixed["audit_after"]
        self.assertTrue(after_fix["epubcheck"]["ok"], after_fix["epubcheck"]["output"])
        self.assertTrue(after_fix["ace"]["available"])
        self.assertEqual(after_fix["ace"]["counts"]["total"], 0)
        self.assertEqual(fixed["report"]["verification"]["new_error_findings"], [])
        self.assertEqual(
            fixed["report"]["verification"]["status"],
            after_fix["status"],
        )

    def test_upgraded_epub_passes_epubcheck_if_available(self):
        import tempfile
        from pathlib import Path

        from epub_validate import find_epubcheck_jar, run_epubcheck

        jar = find_epubcheck_jar()
        if not jar:
            self.skipTest("EPUBCheck no disponible")
        result = upgrade_epub2_bytes(
            _zip_epub(_epub2_files()), "viejo.epub", now="2026-01-02T03:04:05Z"
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "viejo.epub3.epub"
            target.write_bytes(result["epub_bytes"])
            check = run_epubcheck(target, jar, timeout=120)
            self.assertTrue(check.available)
            self.assertTrue(check.ok, check.output)

    def test_save_upgraded_does_not_overwrite(self):
        import tempfile
        from pathlib import Path

        from epub2_upgrade import upgrade_epub2_bytes as _upgrade

        result = _upgrade(
            _zip_epub(_epub2_files()), "viejo.epub", now="2026-01-02T03:04:05Z"
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "salida.epub"
            first = save_upgraded_epub(result, target)
            second = save_upgraded_epub(result, target)
            self.assertEqual(first.name, "salida.epub")
            self.assertEqual(second.name, "salida (2).epub")


if __name__ == "__main__":
    unittest.main()
