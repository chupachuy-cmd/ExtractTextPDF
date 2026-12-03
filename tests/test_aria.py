"""Pruebas de ARIA/DPUB-ARIA y de integridad de IDREF en la conversión."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lxml import etree

from aria_validate import validate_aria_document
from epub_builder import convert_html_to_xhtml


def _doc(body: str, *, lang: str = "es") -> str:
    return (
        '<!DOCTYPE html><html lang="%s"><head><title>Prueba</title></head>'
        "<body><main><article><h1>Capítulo</h1>%s</article></main></body></html>"
        % (lang, body)
    )


class TestAriaValidator(unittest.TestCase):
    def _validate(self, body: str):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.html"
            path.write_text(_doc(body), encoding="utf-8")
            return validate_aria_document(path)

    def test_good_publication_markup(self):
        body = (
            '<section class="notas" role="doc-endnotes" aria-label="Notas">'
            "<ol><li id=\"nota-1\">Texto <a href=\"#r\" role=\"doc-backlink\" "
            'aria-label="Volver a la nota 1">1</a></li></ol></section>'
            '<p><a href="#nota-1" role="doc-noteref" aria-label="Ir a la nota 1">1</a></p>'
            '<span role="doc-pagebreak" aria-label="Página 1" title="1"></span>'
            '<div class="table-scroll" role="region" aria-labelledby="cap-1">'
            '<table><caption id="cap-1">Tabla 1</caption><tbody><tr><td>1</td></tr></tbody></table></div>'
            '<img role="doc-cover" src="cover.png" alt="Portada"/>'
        )
        issues = self._validate(body)
        self.assertEqual([i for i in issues if i.level == "error"], [])

    def test_doc_footnote_inside_doc_endnotes(self):
        body = (
            '<section role="doc-endnotes" aria-label="Notas"><ol><li>'
            '<div role="doc-footnote">Texto</div></li></ol></section>'
        )
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("doc-footnote/doc-endnote dentro", messages)

    def test_doc_endnotes_without_list(self):
        body = '<section role="doc-endnotes" aria-label="Notas"><p>Texto</p></section>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("no contiene una lista", messages)

    def test_pagebreak_without_name(self):
        body = '<span role="doc-pagebreak"></span>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("sin nombre de página", messages)

    def test_region_without_name(self):
        body = '<div role="region"><p>Texto</p></div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("sin nombre accesible", messages)

    def test_broken_labelledby(self):
        body = '<div role="region" aria-labelledby="no-existe"><p>Texto</p></div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("ID inexistente", messages)

    def test_aria_hidden_with_link(self):
        body = '<div aria-hidden="true"><a href="#x">Enlace</a></div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("oculta contenido enfocable", messages)

    def test_positive_tabindex(self):
        body = '<div tabindex="2">Texto</div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("tabindex positivo", messages)

    def test_unknown_role(self):
        body = '<div role="role-inventado">Texto</div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("Rol ARIA desconocido", messages)

    def test_redundant_native_role_is_warning(self):
        body = '<nav role="navigation" aria-label="Índice"><a href="#x">X</a></nav>'
        issues = self._validate(body)
        self.assertTrue(any(i.level == "warning" and "redundante" in i.message for i in issues))

    def test_doc_toc_outside_nav(self):
        body = '<div role="doc-toc"><p>Índice</p></div>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("no permitido", messages)

    def test_epub_type_in_html_is_warning(self):
        body = '<span epub:type="pagebreak" role="doc-pagebreak" aria-label="Página 1"></span>'
        issues = self._validate(body)
        self.assertTrue(any(i.level == "warning" and "epub:type" in i.message for i in issues))

    def test_data_epub_type_unknown_is_error(self):
        body = '<span data-epub-type="inventado"></span>'
        messages = " ".join(i.message for i in self._validate(body))
        self.assertIn("data-epub-type desconocido", messages)

    def test_data_epub_type_wrong_element_is_warning(self):
        body = '<p data-epub-type="pagebreak"></p>'
        issues = self._validate(body)
        self.assertTrue(any(
            i.level == "warning" and "no está previsto" in i.message
            for i in issues
        ))

    def test_data_epub_type_role_mismatch_is_warning(self):
        body = (
            '<span data-epub-type="pagebreak" role="doc-noteref" '
            'aria-label="Página 1"></span>'
        )
        issues = self._validate(body)
        self.assertTrue(any(
            i.level == "warning" and "no coincide" in i.message
            for i in issues
        ))


class TestIdrefConversion(unittest.TestCase):
    def _convert(self, html: str) -> etree._Element:
        xhtml, issues = convert_html_to_xhtml(
            html, lang="es", tag_languages=False,
        )
        self.assertEqual([i for i in issues if i.level == "error"], [])
        return etree.fromstring(xhtml.encode("utf-8"))

    def test_sanitized_id_updates_aria_and_headers(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><title>x</title></head><body><main>'
            '<table><caption id="tabla:1">T</caption><tbody><tr>'
            '<td headers="tabla:1">Dato</td></tr></tbody></table>'
            '<div role="region" aria-labelledby="tabla:1">'
            '<p id="nota:1">Nota</p>'
            '<a id="origen" href="#nota:1">Ir</a>'
            '<p aria-describedby="nota:1">Texto</p>'
            '</div></main></body></html>'
        )
        root = self._convert(html)
        self.assertTrue(root.xpath("//*[@id='nota-1']"))
        self.assertTrue(root.xpath("//*[@aria-labelledby='tabla-1']"))
        self.assertTrue(root.xpath("//*[@aria-describedby='nota-1']"))
        self.assertTrue(root.xpath("//*[@headers='tabla-1']"))
        self.assertTrue(root.xpath("//*[@href='#nota-1']"))

    def test_duplicate_ids_are_unique_and_references_stay_valid(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><title>x</title></head><body><main>'
            '<p id="dup">Uno</p><p id="dup">Dos</p>'
            '<p aria-labelledby="dup">Referencia</p>'
            "</main></body></html>"
        )
        root = self._convert(html)
        ids = root.xpath("//*[@id]/@id")
        self.assertEqual(ids, ["dup", "dup-2"])
        self.assertTrue(root.xpath("//*[@aria-labelledby='dup']"))

    def test_doc_footnote_is_not_added_inside_endnotes(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><title>x</title></head><body><main>'
            '<section role="doc-endnotes" epub:type="endnotes" aria-label="Notas">'
            '<ol><li><div epub:type="footnote" role="doc-footnote" id="n1">Texto</div></li></ol>'
            "</section></main></body></html>"
        )
        root = self._convert(html)
        self.assertFalse(root.xpath("//*[@role='doc-footnote']"))

    def test_data_epub_type_is_converted_to_epub_type(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><title>x</title></head><body><main>'
            '<span data-epub-type="pagebreak" role="doc-pagebreak" '
            'aria-label="Página 1" id="pag-1"></span>'
            "</main></body></html>"
        )
        root = self._convert(html)
        self.assertFalse(root.xpath("//*[@data-epub-type]"))
        self.assertTrue(
            root.xpath("//*[@*[local-name()='type']='pagebreak']")
        )


if __name__ == "__main__":
    unittest.main()
