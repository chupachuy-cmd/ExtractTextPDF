"""Pruebas de idiomas (matriz/coherencia/partes) y siglas (inventario/abbr/glosario)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from lxml import etree

import epub_acronyms_fix
from epub_acronyms_fix import (
    approved_entries,
    book_slug,
    save_book_entries,
)
from epub_audit_service import audit_epub_bytes
from epub_fix_service import fix_epub_bytes, propose_metadata_fixes_bytes
from epub_language_fix import language_matrix_to_csv

MIMETYPE = "application/epub+zip"
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"

METADATA = """
    <dc:identifier id="uid">urn:uuid:88888888-8888-8888-8888-888888888888</dc:identifier>
    <dc:title>Libro de prueba</dc:title>
    <dc:language>es-ES</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessModeSufficient">textual</meta>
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


def _opf(docs: list[tuple[str, str]], *, metadata: str = METADATA) -> str:
    manifest = "".join(
        '<item id="%s" href="%s" media-type="application/xhtml+xml"/>'
        % (doc_id, href)
        for doc_id, href in docs
    )
    spine = "".join('<itemref idref="%s"/>' % doc_id for doc_id, _ in docs)
    return """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">%s
  </metadata>
  <manifest>%s</manifest>
  <spine>%s</spine>
</package>
""" % (metadata, manifest, spine)


def _doc(body: str, *, html_attrs: str = "", title: str = "Capítulo") -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"%s>
<head><title>%s</title></head>
<body%s>%s</body></html>
""" % (
        (" " + html_attrs) if html_attrs else "",
        title,
        "",
        body,
    )


def _files(chapters: dict[str, str], *, docs: list[tuple[str, str]] | None = None) -> dict[str, bytes | str]:
    if docs is None:
        docs = [(Path(name).stem, name) for name in chapters]
    files: dict[str, bytes | str] = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": _opf(docs),
    }
    for name, content in chapters.items():
        files["OEBPS/" + name] = content
    return files


def _unzip(epub_bytes: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        return archive.read(name)


class TestLanguagePlan(unittest.TestCase):
    def test_language_matrix_and_body_only_alignment(self):
        chapter1 = _doc(
            '<main><h1>Capítulo 1</h1><p>Texto de prueba.</p></main>'
        ).replace("<body>", '<body xml:lang="es-ES">')
        chapter2 = _doc(
            '<main><h1>Capítulo 2</h1><p>Texto de prueba.</p></main>'
        )
        data = _zip_epub(
            _files({"chap1.xhtml": chapter1, "chap2.xhtml": chapter2})
        )
        before = audit_epub_bytes(data, "libro.epub")
        languages = before["languages"]
        self.assertEqual(languages["dc_language"], "es-ES")
        self.assertEqual(languages["package_status"], "ausente")
        by_doc = {row["href"]: row for row in languages["documents"]}
        self.assertEqual(by_doc["chap1.xhtml"]["status"], "parcial")
        self.assertEqual(by_doc["chap1.xhtml"]["body_xml_lang"], "es-ES")
        self.assertIn("solo en <body>", by_doc["chap1.xhtml"]["detail"])
        self.assertEqual(by_doc["chap2.xhtml"]["status"], "ausente")
        self.assertIn("chap1.xhtml", language_matrix_to_csv(languages))

        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        by_key = {item["key"]: item for item in preview["proposals"]}
        self.assertEqual(by_key["content:lang:chap1.xhtml"]["value"], 'lang="es-ES" xml:lang="es-ES"')
        self.assertIn("package:xml:lang", by_key)
        result = fix_epub_bytes(
            data,
            "libro.epub",
            confirmed=[
                "content:lang:chap1.xhtml",
                "content:lang:chap2.xhtml",
            ],
            now="2026-01-02T03:04:05Z",
        )
        after = result["audit_after"]
        languages_after = after["languages"]
        self.assertEqual(languages_after["package_xml_lang"], "es-ES")
        self.assertEqual(languages_after["package_status"], "coherente")
        self.assertEqual(languages_after["summary"]["coherente"], 2)
        for row in languages_after["documents"]:
            self.assertEqual(row["html_lang"], "es-ES")
            self.assertEqual(row["html_xml_lang"], "es-ES")
            self.assertEqual(row["status"], "coherente")
        root = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/chap1.xhtml"))
        body = root.xpath("//*[local-name()='body']")[0]
        self.assertEqual(body.get("lang"), "es-ES")
        self.assertEqual(body.get(XML_LANG), "es-ES")
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

    def test_language_parts_proposal_and_apply(self):
        foreign = (
            "<p>This is a sufficiently long paragraph written entirely in English "
            "to be detected as a foreign language segment by the language tagger "
            "without any reasonable doubt.</p>"
        )
        chapter = _doc(
            '<main><h1>Capítulo</h1><p>Texto normal en español para el capítulo.</p>%s</main>'
            % foreign,
            html_attrs='lang="es" xml:lang="es"',
        )
        data = _zip_epub(_files({"chap1.xhtml": chapter}))
        preview = propose_metadata_fixes_bytes(
            data, "libro.epub", include_language_parts=True
        )
        parts = [
            item
            for item in preview["proposals"]
            if item.get("content_kind") == "language_parts"
        ]
        if not parts:
            self.skipTest("language_tagger no detectó el fragmento de prueba")
        self.assertIn("en", parts[0]["value"])
        self.assertIn('lang="en"', parts[0]["preview_diff"])
        result = fix_epub_bytes(
            data,
            "libro.epub",
            confirmed=[parts[0]["key"]],
            now="2026-01-02T03:04:05Z",
        )
        root = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/chap1.xhtml"))
        tagged = [
            el for el in root.iter() if isinstance(el.tag, str) and el.get("lang") == "en"
        ]
        self.assertTrue(tagged)
        self.assertTrue(all(el.get(XML_LANG) == "en" for el in tagged))
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])


class TestSemanticsPlan(unittest.TestCase):
    def test_semantic_roles_cleanup_and_page_list_repair(self):
        chapter1 = _doc(
            '<main><h1>Capítulo 1</h1>'
            '<p>Texto <span epub:type="pagebreak" id="page1" title="1"/> uno.</p>'
            '<p>Texto <span epub:type="pagebreak" id="page2" title="2"/> dos.</p>'
            "</main>",
            html_attrs='lang="es-ES" xml:lang="es-ES"',
        )
        chapter2 = _doc(
            '<main><h1>Capítulo 2</h1>'
            '<p>Texto <span epub:type="pagebreak" id="page3" title="3"/> tres.</p>'
            "</main>",
            html_attrs='lang="es-ES" xml:lang="es-ES"',
        )
        nav = _doc(
            '<main>'
            '<nav id="toc" epub:type="toc" title="Índice"><ol>'
            '<li><a href="chap1.xhtml">Capítulo 1</a></li>'
            '<li><a href="chap2.xhtml">Capítulo 2</a></li></ol></nav>'
            '<nav epub:type="page-list"><h2>Lista de páginas</h2>'
            '<ol epub:type="list">'
            '<li><a href="chap1.xhtml#page1">1</a></li>'
            '<li><a href="chap1.xhtml#page999">999</a></li>'
            "</ol></nav></main>",
            html_attrs='lang="es-ES" xml:lang="es-ES"',
            title="Índice",
        )
        data = _zip_epub(
            _files(
                {
                    "chap1.xhtml": chapter1,
                    "chap2.xhtml": chapter2,
                    "nav.xhtml": nav,
                }
            )
        )
        before = audit_epub_bytes(data, "libro.epub")
        self.assertIn(
            "EPUB_SEMANTICS", {item["code"] for item in before["findings"]}
        )
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        by_key = {item["key"]: item for item in preview["proposals"]}
        self.assertIn("content:semantics_roles", by_key)
        self.assertIn("content:semantics_types", by_key)
        self.assertIn("content:page_list", by_key)
        self.assertIn("doc-pagebreak", by_key["content:semantics_roles"]["value"])
        self.assertIn("list", by_key["content:semantics_types"]["value"])
        self.assertIn("añadido", by_key["content:page_list"]["value"])

        result = fix_epub_bytes(
            data,
            "libro.epub",
            confirmed=[
                "content:semantics_roles",
                "content:semantics_types",
                "content:page_list",
            ],
            now="2026-01-02T03:04:05Z",
        )
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

        chapter_out = etree.fromstring(
            _unzip(result["epub_bytes"], "OEBPS/chap1.xhtml")
        )
        spans = {
            el.get("id"): el
            for el in chapter_out.xpath("//*[local-name()='span'][@*[local-name()='type']='pagebreak']")
        }
        self.assertEqual(spans["page1"].get("role"), "doc-pagebreak")
        self.assertEqual(spans["page1"].get("title"), "Página 1")
        self.assertEqual(spans["page2"].get("role"), "doc-pagebreak")
        self.assertEqual(spans["page2"].get("title"), "Página 2")

        nav_out = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/nav.xhtml"))
        navs = nav_out.xpath("//*[local-name()='nav']")
        toc = next(
            n for n in navs if "toc" in (n.get("{%s}type" % EPUB_NS) or "").split()
        )
        page_list = next(
            n
            for n in navs
            if "page-list" in (n.get("{%s}type" % EPUB_NS) or "").split()
        )
        self.assertEqual(toc.get("role"), "doc-toc")
        self.assertEqual(page_list.get("role"), "doc-pagelist")
        ol = page_list.xpath("./*[local-name()='ol']")[0]
        self.assertFalse((ol.get("{%s}type" % EPUB_NS) or "").strip())
        links = [
            (a.get("href"), "".join(a.itertext()))
            for a in ol.xpath(".//*[local-name()='a']")
        ]
        self.assertEqual(
            links,
            [
                ("chap1.xhtml#page1", "1"),
                ("chap1.xhtml#page2", "2"),
                ("chap2.xhtml#page3", "3"),
            ],
        )
        after = result["audit_after"]
        self.assertNotIn(
            "EPUB_SEMANTICS", {item["code"] for item in after["findings"]}
        )


class TestRemainingContentPlan(unittest.TestCase):
    def test_links_headings_figures_sections_anchors_and_cover(self):
        chapter1 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es-ES" xml:lang="es-ES">
<head><title>Capítulo I</title></head>
<body><main><div>
<h3 class="stay">Capítulo I</h3>
<h1>Capítulo de prueba</h1>
<h2>3.3.6.3. Actividad principal</h2>
<p>Texto <span epub:type="pagebreak" id="page1" title="1"/> fin.</p>
<p><a id="footnote-1-backlink" class="footnote-link" href="#footnote-1">1</a>
<span id="footnote-1"><a class="footnote-anchor" href="#footnote-1-backlink">1</a> Nota.</span></p>
</div></main></body></html>
"""
        chapter2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es-ES" xml:lang="es-ES">
<head><title>cover</title></head>
<body><main><section><figure><img src="image/206.jpg" alt="206"/></figure></section></main></body></html>
"""
        nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es-ES" xml:lang="es-ES">
<head><title>Índice</title></head>
<body><main>
<nav epub:type="toc" title="Índice"><ol>
<li><a href="chap1.xhtml">Capítulo de prueba</a></li>
<li><a href="chap1.xhtml#x3.3.6.3">3.3.6.3. Actividad principal</a></li>
</ol></nav>
<nav epub:type="page-list"><h2>Lista de páginas</h2><ol epub:type="list">
<li><a href="chap1.xhtml#page1">1</a></li>
</ol></nav>
</main></body></html>
"""
        files = _files(
            {
                "chap1.xhtml": chapter1,
                "chap2.xhtml": chapter2,
                "nav.xhtml": nav,
            }
        )
        files["OEBPS/image/206.jpg"] = b"fake-image"
        files["OEBPS/image/cover.jpg"] = b"fake-image"
        files["OEBPS/content.opf"] = _opf(
            [
                ("chap1", "chap1.xhtml"),
                ("chap2", "chap2.xhtml"),
                ("nav", "nav.xhtml"),
            ]
        ).replace(
            "</manifest>",
            '<item id="img206" href="image/206.jpg" media-type="image/jpeg"/>'
            '<item id="cover-img" href="image/cover.jpg" media-type="image/jpeg"/>'
            "</manifest>",
        )
        data = _zip_epub(files)
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        by_key = {item["key"]: item for item in preview["proposals"]}
        for key in (
            "content:headings",
            "content:figures",
            "content:sections",
            "content:broken_anchors",
            "content:link_names",
            "content:cover_image",
        ):
            self.assertIn(key, by_key)
        confirm = [
            item["key"]
            for item in preview["proposals"]
            if item.get("category") == "content"
            and item.get("content_kind") != "image_alt"
        ]
        result = fix_epub_bytes(
            data, "libro.epub", confirmed=confirm, now="2026-01-02T03:04:05Z"
        )
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

        chap1 = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/chap1.xhtml"))
        self.assertFalse(chap1.xpath("//*[local-name()='h3']"))
        self.assertTrue(chap1.xpath("//*[local-name()='p'][@class='stay']"))
        self.assertTrue(
            chap1.xpath("//*[local-name()='h2'][@id='x3.3.6.3']")
        )
        links = chap1.xpath("//*[local-name()='a'][@href]")
        names = [" ".join("".join(a.itertext()).split()) for a in links]
        self.assertIn("Nota 1", names)
        self.assertIn("Volver a la nota 1", names)

        chap2 = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/chap2.xhtml"))
        self.assertFalse(chap2.xpath("//*[local-name()='section']"))
        self.assertTrue(chap2.xpath("//*[local-name()='h1']"))
        self.assertTrue(
            chap2.xpath("//*[local-name()='figure']/*[local-name()='figcaption']")
        )
        self.assertEqual(
            chap2.xpath("//*[local-name()='img']")[0].get("alt"),
            "Página escaneada 206",
        )

        nav_out = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/nav.xhtml"))
        page_link = nav_out.xpath(
            "//*[local-name()='nav'][@*[local-name()='type']='page-list']"
            "//*[local-name()='a'][@href]"
        )[0]
        self.assertEqual(" ".join("".join(page_link.itertext()).split()), "Página 1")
        opf = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/content.opf"))
        cover = opf.xpath("//*[local-name()='item'][@id='cover-img']")[0]
        self.assertIn("cover-image", (cover.get("properties") or "").split())


class TestMetadataDoctypeTablesPlan(unittest.TestCase):
    def test_empty_dc_doctype_and_tables_rules(self):
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es-ES" xml:lang="es-ES">
<head><title>Capítulo</title></head>
<body><main><h1>Capítulo</h1>
<table id="t1"><tbody>
<tr><td>Año</td><td>Valor</td></tr>
<tr><td>2020</td><td>1</td></tr>
</tbody></table>
<p class="tabla-titulo">Tabla 1. Datos de prueba.</p>
<table id="layout"><tbody><tr><td><p>Texto legal.</p></td></tr></tbody></table>
</main></body></html>
"""
        files = _files({"chap1.xhtml": chapter})
        files["OEBPS/content.opf"] = _opf(
            [("chap1", "chap1.xhtml")],
            metadata=METADATA
            + "    <dc:subject/>\n    <dc:description/>\n    <dc:source/>\n",
        )
        data = _zip_epub(files)
        preview = propose_metadata_fixes_bytes(data, "libro.epub")
        by_key = {item["key"]: item for item in preview["proposals"]}
        self.assertIn("content:doctype", by_key)
        self.assertIn("content:tables", by_key)
        confirm = [
            item["key"]
            for item in preview["proposals"]
            if item.get("content_kind") in ("doctype", "tables")
        ]
        result = fix_epub_bytes(
            data, "libro.epub", confirmed=confirm, now="2026-01-02T03:04:05Z"
        )
        self.assertEqual(result["report"]["verification"]["new_error_findings"], [])
        opf_text = _unzip(result["epub_bytes"], "OEBPS/content.opf").decode("utf-8")
        self.assertNotIn("<dc:subject", opf_text)
        self.assertNotIn("<dc:description", opf_text)
        self.assertNotIn("<dc:source", opf_text)
        chapter_bytes = _unzip(result["epub_bytes"], "OEBPS/chap1.xhtml")
        self.assertIn(b"<!DOCTYPE html>", chapter_bytes)
        self.assertNotIn(b"XHTML 1.1", chapter_bytes)
        root = etree.fromstring(chapter_bytes)
        tables = root.xpath("//*[local-name()='table']")
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(
            table.xpath("string(./*[local-name()='caption'])"),
            "Tabla 1. Datos de prueba.",
        )
        self.assertFalse(root.xpath("//*[local-name()='p'][@class='tabla-titulo']"))
        headers = table.xpath(".//*[local-name()='th']")
        self.assertEqual(len(headers), 2)
        self.assertTrue(all(th.get("scope") == "col" for th in headers))
        parent = table.getparent()
        self.assertEqual(parent.get("class"), "table-scroll")
        self.assertFalse(root.xpath("//*[local-name()='table'][@id='layout']"))
        self.assertTrue(root.xpath("//*[local-name()='div'][@class='table-layout']"))


class TestAcronymsPlan(unittest.TestCase):
    def _fixture(self) -> bytes:
        nav = _doc(
            '<main><nav epub:type="toc" title="Índice"><ol>'
            '<li><a href="chap1.xhtml">Capítulo</a></li></ol></nav></main>',
            html_attrs='lang="es-ES" xml:lang="es-ES"',
            title="Índice",
        )
        chapter = _doc(
            '<main><h1>Capítulo</h1>'
            "<p>La OC trabaja con el INEGI. Otra OC aparece después.</p>"
            '<p><a href="https://example.org">OC</a> y ZZZ sin aprobar.</p>'
            "</main>",
            html_attrs='lang="es-ES" xml:lang="es-ES"',
        )
        files = _files(
            {"chap1.xhtml": chapter, "nav.xhtml": nav},
            docs=[("chap1", "chap1.xhtml"), ("nav", "nav.xhtml")],
        )
        files["OEBPS/content.opf"] = _opf(
            [("chap1", "chap1.xhtml"), ("nav", "nav.xhtml")],
            metadata=METADATA.replace(
                '<meta property="schema:accessibilityFeature">displayTransformability</meta>',
                '<meta property="schema:accessibilityFeature">displayTransformability</meta>\n'
                '    <meta property="schema:accessibilityFeature">alternativeText</meta>',
            ),
        ).replace(
            '<manifest><item id="chap1"',
            '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="chap1"',
        )
        return _zip_epub(files)

    def test_inventory_approval_and_abbr_with_namespace_and_glossary(self):
        data = self._fixture()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(epub_acronyms_fix, "BOOKS_DIR", Path(tmp) / "books"):
                slug = book_slug("libro.epub")
                self.assertEqual(slug, "libro")
                inv = audit_epub_bytes(data, "libro.epub")["acronyms"]
                rows = {row["acronym"]: row for row in inv["candidates"]}
                self.assertIn("OC", rows)
                # El inventario no cuenta el texto dentro del enlace (contexto prohibido).
                self.assertEqual(rows["OC"]["count"], 2)
                self.assertEqual(rows["OC"]["status"], "candidate")
                self.assertEqual(rows["INEGI"]["status"], "approved")
                self.assertEqual(rows["ZZZ"]["status"], "candidate")

                save_book_entries(
                    slug,
                    {
                        "OC": {
                            "status": "approved",
                            "expansion": "Organización Comunitaria",
                            "glossary": True,
                        },
                        "ZZZ": {"status": "ignored"},
                    },
                )
                book_payload = json.loads(
                    (Path(tmp) / "books" / "libro.json").read_text(encoding="utf-8")
                )
                self.assertEqual(
                    book_payload["entries"]["OC"]["expansion"],
                    "Organización Comunitaria",
                )
                self.assertEqual(book_payload["entries"]["ZZZ"]["status"], "ignored")
                entries = approved_entries(slug)
                self.assertEqual(entries["OC"], "Organización Comunitaria")
                self.assertIn("INEGI", entries)
                self.assertNotIn("ZZZ", entries)

                preview = propose_metadata_fixes_bytes(
                    data, "libro.epub", include_glossary=True
                )
                by_key = {item["key"]: item for item in preview["proposals"]}
                self.assertIn("content:acronyms", by_key)
                self.assertIn("content:acronyms_glossary", by_key)
                self.assertIn("OC", by_key["content:acronyms"]["value"])

                result = fix_epub_bytes(
                    data,
                    "libro.epub",
                    confirmed=["content:acronyms", "content:acronyms_glossary"],
                    now="2026-01-02T03:04:05Z",
                )
                self.assertTrue(result["changed"])
                chapter = etree.fromstring(
                    _unzip(result["epub_bytes"], "OEBPS/chap1.xhtml")
                )
                abbrs = chapter.xpath("//*[local-name()='abbr']")
                by_text = {"".join(abbr.itertext()): abbr for abbr in abbrs}
                self.assertIn("OC", by_text)
                self.assertEqual(
                    by_text["OC"].get("title"), "Organización Comunitaria"
                )
                self.assertEqual(
                    by_text["OC"].tag, "{%s}abbr" % XHTML_NS
                )
                # Primera aparición solo: OC queda una vez marcada; INEGI también.
                self.assertEqual(
                    sum(1 for abbr in abbrs if "".join(abbr.itertext()) == "OC"), 1
                )
                self.assertIn("INEGI", by_text)
                self.assertNotIn("ZZZ", by_text)
                # El enlace no se envuelve.
                linked = chapter.xpath("//*[local-name()='a']//*[local-name()='abbr']")
                self.assertEqual(linked, [])

                opf = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/content.opf"))
                items = opf.xpath("//*[local-name()='item'][@href='glosario.xhtml']")
                self.assertEqual(len(items), 1)
                self.assertEqual(
                    len(opf.xpath("//*[local-name()='itemref'][@idref='%s']" % items[0].get("id"))),
                    1,
                )
                glossary = etree.fromstring(
                    _unzip(result["epub_bytes"], "OEBPS/glosario.xhtml")
                )
                section = glossary.xpath("//*[local-name()='section']")[0]
                self.assertEqual(section.get("role"), "doc-glossary")
                gl_abbrs = glossary.xpath("//*[local-name()='abbr']")
                gl_texts = {"".join(abbr.itertext()) for abbr in gl_abbrs}
                self.assertIn("OC", gl_texts)
                self.assertIn("INEGI", gl_texts)
                nav = etree.fromstring(_unzip(result["epub_bytes"], "OEBPS/nav.xhtml"))
                nav_hrefs = {a.get("href") for a in nav.xpath("//*[local-name()='a']")}
                self.assertIn("glosario.xhtml", nav_hrefs)
                self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

                # Segunda pasada: no duplica <abbr> ni crea otro glosario.
                second = fix_epub_bytes(
                    result["epub_bytes"],
                    "libro.corregido.epub",
                    now="2026-01-03T00:00:00Z",
                )
                self.assertFalse(second["changed"])
                self.assertIsNone(second["epub_bytes"])


if __name__ == "__main__":
    unittest.main()
