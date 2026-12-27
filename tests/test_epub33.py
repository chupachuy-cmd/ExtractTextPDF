"""Pruebas de EPUB 3.3 Core y del endurecimiento del empaquetado."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

from epub_builder import (
    MIMETYPE,
    analyze_folder,
    build_book,
    build_epub_bytes,
    _safe_resource_name,
)
from epub_spec_validate import validate_epub_spec

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "cc448"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NS = {"opf": OPF_NS, "dc": DC_NS}

PNG_1x1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _write_source(root: Path, body: str, *, image_name: str = "foo bar.png") -> Path:
    source = root / "source"
    (source / "image").mkdir(parents=True)
    (source / "styles.css").write_text("img{max-width:100%;}\n", encoding="utf-8")
    (source / "index.html").write_text(
        "<!DOCTYPE html><html lang=\"es\"><head><title>Prueba</title>"
        "<link rel=\"stylesheet\" href=\"styles.css\"></head><body>"
        "<h1>Prueba</h1>" + body + "</body></html>",
        encoding="utf-8",
    )
    (source / "image" / image_name).write_bytes(PNG_1x1)
    return source


class TestEpub33(unittest.TestCase):
    def test_safe_resource_name(self):
        self.assertEqual(_safe_resource_name("foo bar.png"), "foo-bar.png")
        self.assertEqual(_safe_resource_name("a:b*c?.png"), "a-b-c-.png")
        self.assertEqual(_safe_resource_name("..."), "recurso")
        self.assertLessEqual(len(_safe_resource_name("x" * 400 + ".png").encode("utf-8")), 240)

    def test_mimetype_zip_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "epub"
            (folder / "META-INF").mkdir(parents=True)
            (folder / "mimetype").write_text(MIMETYPE, encoding="ascii")
            data = build_epub_bytes(folder)
            with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
                first = zf.infolist()[0]
                self.assertEqual(first.filename, "mimetype")
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(first.extra, b"")
                self.assertEqual(zf.read("mimetype"), MIMETYPE.encode("ascii"))

    @unittest.skipUnless(SOURCE.is_dir(), "Se necesita la muestra cc448")
    def test_sample_is_conformant(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = analyze_folder(SOURCE)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "cc448_epub",
                Path(tmp) / "cc448.epub",
                overwrite=True,
            )
            self.assertEqual([i for i in validate_epub_spec(folder) if i.level == "error"], [])

    def test_image_names_are_sanitized_and_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p><img src="image/foo bar.png" alt="Imagen de prueba"></p>',
            )
            book = analyze_folder(source)
            folder, epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            self.assertTrue((folder / "OEBPS" / "image" / "foo-bar.png").is_file())
            xhtml = (folder / "OEBPS" / "index.xhtml").read_text(encoding="utf-8")
            self.assertIn('src="image/foo-bar.png"', xhtml)
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            self.assertTrue(
                any(i.get("href") == "image/foo-bar.png" for i in opf.xpath("//opf:item", namespaces=NS))
            )

    def test_single_title_and_typed_identifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = analyze_folder(SOURCE) if SOURCE.is_dir() else None
            if book is None:
                self.skipTest("Se necesita la muestra cc448")
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "cc448_epub",
                Path(tmp) / "cc448.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            self.assertEqual(len(opf.xpath("//dc:title", namespaces=NS)), 1)
            self.assertTrue(opf.xpath("//dc:identifier[@id='doi-id']", namespaces=NS))
            self.assertTrue(opf.xpath("//dc:identifier[@id='isbn-id']", namespaces=NS))
            self.assertTrue(opf.xpath("//opf:meta[@property='identifier-type']", namespaces=NS))

    @unittest.skipUnless(SOURCE.is_dir(), "Se necesita la muestra cc448")
    def test_accessibility_discovery_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = analyze_folder(SOURCE)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "cc448_epub",
                Path(tmp) / "cc448.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            self.assertTrue(opf.xpath("//opf:meta[@property='schema:accessMode']", namespaces=NS))
            self.assertTrue(opf.xpath("//opf:meta[@property='schema:accessibilityFeature']", namespaces=NS))
            self.assertTrue(opf.xpath("//opf:meta[@property='schema:accessibilityHazard']", namespaces=NS))
            self.assertTrue(opf.xpath("//opf:meta[@property='schema:accessibilitySummary']", namespaces=NS))

    def test_accessibility_reading_modes_and_display_transformability(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p>Texto de prueba <img src="image/foo bar.png" alt="Imagen de prueba"></p>',
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            sufficient = opf.xpath(
                "//opf:meta[@property='schema:accessModeSufficient']/text()",
                namespaces=NS,
            )
            self.assertEqual(sufficient, ["textual"])
            features = opf.xpath(
                "//opf:meta[@property='schema:accessibilityFeature']/text()",
                namespaces=NS,
            )
            self.assertIn("displayTransformability", features)
            self.assertIn("alternativeText", features)
            summary = opf.xpath(
                "//opf:meta[@property='schema:accessibilitySummary']/text()",
                namespaces=NS,
            )[0]
            self.assertIn("reflowable", summary)
            self.assertIn("síntesis de voz", summary)

            book.visual_essential = True
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub2",
                Path(tmp) / "out2.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            sufficient = opf.xpath(
                "//opf:meta[@property='schema:accessModeSufficient']/text()",
                namespaces=NS,
            )
            self.assertEqual(sufficient, ["textual,visual"])

    def test_inline_svg_sets_manifest_property(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                '<rect width="10" height="10"/></svg></p>',
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            items = [
                i for i in opf.xpath("//opf:item", namespaces=NS)
                if i.get("href") == "index.xhtml"
            ]
            self.assertTrue(items)
            self.assertIn("svg", (items[0].get("properties") or "").split())

    def test_mathml_manifest_property(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p>Energía: <math xmlns="http://www.w3.org/1998/Math/MathML" '
                'display="inline"><mi>E</mi><mo>=</mo><mi>m</mi>'
                '<msup><mi>c</mi><mn>2</mn></msup></math></p>',
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            items = [
                i for i in opf.xpath("//opf:item", namespaces=NS)
                if i.get("href") == "index.xhtml"
            ]
            self.assertTrue(items)
            self.assertIn("mathml", (items[0].get("properties") or "").split())
            features = opf.xpath(
                "//opf:meta[@property='schema:accessibilityFeature']/text()",
                namespaces=NS,
            )
            self.assertIn("MathML", features)
            self.assertEqual(
                [i for i in validate_epub_spec(folder) if i.level == "error"], []
            )

    def test_optional_conformance_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p>Texto de prueba <img src="image/foo bar.png" alt="Imagen de prueba"></p>',
            )
            book = analyze_folder(source)
            book.accessibility_conforms = True
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            opf = etree.parse(str(folder / "OEBPS" / "content.opf")).getroot()
            self.assertTrue(
                opf.xpath("//opf:meta[@property='dcterms:conformsTo']", namespaces=NS)
            )

    def test_pagebreak_generates_page_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p><span epub:type="pagebreak" role="doc-pagebreak" '
                'id="pag-1" title="1"></span>Contenido de la página.</p>',
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            nav = etree.parse(str(folder / "OEBPS" / "toc.xhtml")).getroot()
            self.assertTrue(
                nav.xpath("//*[local-name()='nav' and @*[local-name()='type']='page-list']")
            )
            self.assertTrue(
                nav.xpath("//*[local-name()='nav' and @*[local-name()='type']='page-list']"
                          "//*[local-name()='a' and contains(@href,'pag-1')]")
            )
            self.assertEqual(
                [i for i in validate_epub_spec(folder) if i.level == "error"], []
            )

    def test_remote_image_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_source(
                Path(tmp),
                '<p><img src="https://example.com/remote.png" alt="Remota"></p>',
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book,
                Path(tmp) / "out_epub",
                Path(tmp) / "out.epub",
                overwrite=True,
            )
            issues = validate_epub_spec(folder)
            messages = " ".join(i.message for i in issues if i.level == "error")
            self.assertIn("Imagen remota", messages)
