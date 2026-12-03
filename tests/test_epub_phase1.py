"""Pruebas de la Fase 1 EPUB: OCF, package, manifiesto, spine y metadatos."""

from __future__ import annotations

import io
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

from epub_builder import MIMETYPE, analyze_folder, build_book, build_epub_bytes

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NS = {"opf": OPF_NS, "dc": DC_NS}
MODIFIED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")

PNG_1x1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _source(root: Path) -> Path:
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
    (source / "image" / "cover.png").write_bytes(PNG_1x1)
    return source


class TestEpubPhase1(unittest.TestCase):
    def _build(self, tmp: Path):
        source = _source(tmp)
        book = analyze_folder(source)
        return build_book(
            book,
            tmp / "out_epub",
            tmp / "out.epub",
            overwrite=True,
        )

    def test_mimetype_is_first_stored_and_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            _folder, epub, _issues = self._build(Path(tmp))
            with zipfile.ZipFile(io.BytesIO(epub.read_bytes())) as zf:
                first = zf.infolist()[0]
                self.assertEqual(first.filename, "mimetype")
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(first.extra, b"")
                self.assertEqual(zf.read("mimetype"), MIMETYPE.encode("ascii"))

    def test_container_has_one_valid_rootfile(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, _epub, _issues = self._build(Path(tmp))
            root = etree.parse(str(folder / "META-INF" / "container.xml")).getroot()
            ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
            rootfiles = root.xpath("//c:rootfile", namespaces=ns)
            self.assertEqual(len(rootfiles), 1)
            self.assertEqual(rootfiles[0].get("full-path"), "OEBPS/content.opf")
            self.assertEqual(
                rootfiles[0].get("media-type"), "application/oebps-package+xml"
            )
            self.assertFalse(rootfiles[0].get("full-path", "").startswith("/"))

    def test_package_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, _epub, _issues = self._build(Path(tmp))
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            self.assertEqual(opf.get("version"), "3.0")
            unique = opf.get("unique-identifier")
            identifiers = opf.xpath("//dc:identifier", namespaces=NS)
            self.assertTrue(
                any(i.get("id") == unique and (i.text or "").strip() for i in identifiers)
            )
            titles = opf.xpath("//dc:title", namespaces=NS)
            self.assertEqual(len(titles), 1)
            self.assertTrue((titles[0].text or "").strip())
            languages = opf.xpath("//dc:language", namespaces=NS)
            self.assertEqual(len(languages), 1)
            self.assertRegex((languages[0].text or "").strip(), BCP47_RE)
            modified = opf.xpath(
                "//opf:meta[@property='dcterms:modified']", namespaces=NS
            )
            self.assertEqual(len(modified), 1)
            self.assertRegex((modified[0].text or "").strip(), MODIFIED_RE)

    def test_manifest_is_exhaustive_and_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, _epub, _issues = self._build(Path(tmp))
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            items = opf.xpath("//opf:manifest/opf:item", namespaces=NS)
            ids = [i.get("id") for i in items]
            hrefs = [i.get("href") for i in items]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(len(hrefs), len(set(hrefs)))
            for item in items:
                self.assertTrue(item.get("id"))
                self.assertTrue(item.get("href"))
                self.assertTrue(item.get("media-type"))
                self.assertFalse((item.get("href") or "").startswith("/"))
                self.assertNotIn(item.get("href"), ("mimetype", "META-INF/container.xml"))
                self.assertTrue((folder / "OEBPS" / item.get("href")).is_file())
            # No debe haber archivos del paquete sin declarar (salvo el OPF).
            declared = {(folder / "OEBPS" / h).resolve() for h in hrefs}
            for path in (folder / "OEBPS").rglob("*"):
                if path.is_file() and path.name != "content.opf":
                    self.assertIn(path.resolve(), declared, path.as_posix())
            nav_items = [
                i for i in items if "nav" in (i.get("properties") or "").split()
            ]
            self.assertEqual(len(nav_items), 1)

    def test_spine_is_complete_and_linear(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, _epub, _issues = self._build(Path(tmp))
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            items = opf.xpath("//opf:manifest/opf:item", namespaces=NS)
            by_id = {i.get("id"): i for i in items}
            refs = opf.xpath("//opf:spine/opf:itemref", namespaces=NS)
            self.assertTrue(refs)
            ids = [r.get("idref") for r in refs]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertTrue(all(i in by_id for i in ids))
            self.assertTrue(any(r.get("linear") != "no" for r in refs))
            spine_hrefs = {by_id[i].get("href") for i in ids}
            # Todos los documentos XHTML de contenido deben estar en el spine.
            for item in items:
                if item.get("media-type") == "application/xhtml+xml":
                    self.assertIn(item.get("href"), spine_hrefs, item.get("href"))


if __name__ == "__main__":
    unittest.main()
