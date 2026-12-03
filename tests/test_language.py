"""Pruebas del etiquetado de idioma de partes (WCAG 3.1.2)."""

from __future__ import annotations

import unittest

from lxml import etree, html as lxml_html

from epub_builder import convert_html_to_xhtml
from language_tagger import (
    TagOptions,
    mirror_xml_lang,
    tag_folder_html,
    tag_html,
    tag_tree,
)


SPANISH = (
    "Los resultados son consistentes con estudios previos y la revisión "
    "de la literatura especializada sobre el tema."
)
ENGLISH = (
    "The results are consistent with previous studies and the literature "
    "review on the subject."
)
FRENCH = (
    "Le rôle des institutions est essentiel pour comprendre la croissance "
    "économique et le développement social."
)
ITALIAN = (
    "Il ruolo delle istituzioni è essenziale per capire la crescita "
    "economica e lo sviluppo sociale."
)


def _doc(body: str, lang: str = "es") -> str:
    return (
        '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">'
        "<title>Prueba</title></head><body><main><article>%s</article></main>"
        "</body></html>" % (lang, body)
    )


def _root(html: str):
    return lxml_html.fromstring(html)


class TestLanguageTagger(unittest.TestCase):
    def test_spanish_has_no_part_tags(self):
        html = _doc("<p>%s</p>" % SPANISH)
        out, report = tag_html(html)
        self.assertEqual(report.tags, [])
        self.assertEqual(out, html)

    def test_english_block(self):
        out, report = tag_html(_doc("<p>%s</p>" % ENGLISH))
        root = _root(out)
        self.assertEqual(root.xpath("//p/@lang"), ["en"])
        self.assertEqual(report.tags[0].lang, "en")

    def test_french_block(self):
        out, _report = tag_html(_doc("<p>%s</p>" % FRENCH))
        self.assertEqual(_root(out).xpath("//p/@lang"), ["fr"])

    def test_italian_block(self):
        out, _report = tag_html(_doc("<p>%s</p>" % ITALIAN))
        self.assertEqual(_root(out).xpath("//p/@lang"), ["it"])

    def test_mixed_quote_becomes_span(self):
        body = (
            "<p>Como señala el autor, “%s”, la conclusión es provisional.</p>"
            % ENGLISH
        )
        out, _report = tag_html(_doc(body))
        root = _root(out)
        self.assertEqual(root.xpath("//p/@lang"), [])
        self.assertEqual(root.xpath("//span/@lang"), ["en"])
        self.assertIn(ENGLISH, "".join(root.xpath("//span//text()")))

    def test_italic_title_gets_lang(self):
        body = "<p>La obra <em>The Great Gatsby</em> es un clásico.</p>"
        out, _report = tag_html(_doc(body))
        self.assertEqual(_root(out).xpath("//em/@lang"), ["en"])

    def test_known_one_word_heading(self):
        out, _report = tag_html(_doc("<h2>Résumé</h2>"))
        self.assertEqual(_root(out).xpath("//h2/@lang"), ["fr"])

    def test_known_heading_in_base_language_is_not_tagged(self):
        out, report = tag_html(_doc("<h2>Introduction</h2>", lang="fr"), "fr")
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//h2[@lang]"), [])

    def test_short_term_is_not_tagged(self):
        body = "<p>El <span class=\"versalitas\">software</span> es libre.</p>"
        out, report = tag_html(_doc(body))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//*[@lang][local-name()!='html']"), [])

    def test_url_formula_and_code_are_not_tagged(self):
        body = (
            "<p>Consulta https://doi.org/10.1234/abcd y la fórmula "
            "<code>E = mc2</code> en el texto.</p>"
        )
        out, report = tag_html(_doc(body))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//*[@lang][local-name()!='html']"), [])

    def test_note_gets_lang(self):
        body = (
            '<aside class="notas"><ol><li id="nota-1">%s</li></ol></aside>'
            % ENGLISH
        )
        out, _report = tag_html(_doc(body))
        self.assertEqual(_root(out).xpath("//li/@lang"), ["en"])

    def test_table_cell_gets_lang(self):
        body = (
            "<table><caption>Datos</caption><tbody><tr>"
            "<td>%s</td><td>45</td></tr></tbody></table>" % ENGLISH
        )
        out, _report = tag_html(_doc(body))
        self.assertEqual(_root(out).xpath("//td/@lang"), ["en"])

    def test_math_is_not_tagged(self):
        body = (
            "<p>La fórmula es <math><mtext>%s</mtext></math>.</p>" % ENGLISH
        )
        out, report = tag_html(_doc(body))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//*[@lang][local-name()!='html']"), [])

    def test_plain_text_formula_is_not_tagged(self):
        body = (
            "<p>= (10 𝑔 𝑐𝑚) (6.022𝑥10 𝑚𝑜𝑙é𝑐𝑢𝑙𝑎𝑠 𝑚𝑜𝑙∙𝑔) "
            "270 𝑔 𝑚𝑜𝑙∙𝑔</p>"
        )
        out, report = tag_html(_doc(body))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//*[@lang][local-name()!='html']"), [])

    def test_tag_folder_html(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            target = folder / "cap.html"
            target.write_text(
                _doc("<p>%s</p>" % ENGLISH), encoding="utf-8"
            )
            changed, tags = tag_folder_html(folder)
            self.assertEqual(changed, 1)
            self.assertEqual(tags, 1)
            self.assertIn('lang="en"', target.read_text(encoding="utf-8"))
            # Segunda pasada: idempotente.
            changed2, tags2 = tag_folder_html(folder)
            self.assertEqual((changed2, tags2), (0, 0))

    def test_accessibility_validator_flags_lang_mismatch(self):
        import tempfile
        from pathlib import Path

        from a11y_validate import validate_document

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.xhtml"
            path.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">'
                "<head><title>Prueba</title></head><body><main>"
                '<p lang="en" xml:lang="fr">Text</p>'
                "</main></body></html>",
                encoding="utf-8",
            )
            messages = " ".join(i.message for i in validate_document(path))
            self.assertIn("no coinciden", messages)

    def test_bibliography_is_never_tagged(self):
        body = (
            '<div class="bibliografia">'
            "<h2>Referencias</h2>"
            '<p class="referencia">García, M. (2020). «%s». '
            "Journal of Development Studies, 56(3), 45-67.</p>"
            '<p class="referencia">Dupont, J. (2018). «%s». '
            "Revue française, 12(2), 1-20.</p>"
            "</div>" % (ENGLISH, FRENCH)
        )
        out, report = tag_html(_doc(body))
        root = _root(out)
        self.assertEqual(root.xpath("//div[contains(@class,'bibliografia')]//*[@lang]"), [])
        self.assertEqual(root.xpath("//div[contains(@class,'bibliografia')]//@lang"), [])
        self.assertEqual(report.tags, [])
        self.assertGreaterEqual(report.skipped_bibliography, 1)

    def test_reference_paragraph_is_skipped(self):
        body = '<p class="referencia">%s</p>' % ENGLISH
        out, report = tag_html(_doc(body))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//*[@lang][local-name()!='html']"), [])

    def test_bibliography_heading_is_skipped_even_outside_container(self):
        out, report = tag_html(_doc("<h2>References</h2>"))
        self.assertEqual(report.tags, [])
        self.assertEqual(_root(out).xpath("//h2[@lang]"), [])

    def test_idempotent(self):
        body = "<p>%s</p><p>%s</p>" % (ENGLISH, FRENCH)
        first, report1 = tag_html(_doc(body))
        second, report2 = tag_html(first)
        self.assertEqual(len(report1.tags), 2)
        self.assertEqual(report2.tags, [])
        self.assertEqual(first, second)

    def test_base_language_is_configurable(self):
        body = "<p>%s</p><p>%s</p>" % (SPANISH, ENGLISH)
        out, _report = tag_html(_doc(body, lang="en"), "en")
        root = _root(out)
        self.assertEqual(root.xpath("//p/@lang"), ["es"])
        self.assertEqual(len(root.xpath("//p[@lang='en']")), 0)

    def test_options_restrict_candidates(self):
        # Si el italiano no es candidato, no debe etiquetarse como italiano.
        out, report = tag_html(
            _doc("<p>%s</p>" % ITALIAN),
            options=TagOptions(candidates=("en", "fr")),
        )
        self.assertNotIn("it", [tag.lang for tag in report.tags])
        self.assertNotIn("it", _root(out).xpath("//@lang"))


class TestEpubLanguage(unittest.TestCase):
    def test_html_to_xhtml_mirrors_xml_lang(self):
        html = _doc("<p>%s</p>" % ENGLISH)
        xhtml, _issues = convert_html_to_xhtml(
            html, lang="es", tag_languages=True,
        )
        root = etree.fromstring(xhtml.encode("utf-8"))
        self.assertEqual(root.xpath("//*[local-name()='p']/@lang"), ["en"])
        self.assertEqual(
            root.xpath(
                "//*[local-name()='p']/@xml:lang",
                namespaces={"xml": "http://www.w3.org/XML/1998/namespace"},
            ),
            ["en"],
        )

    def test_existing_lang_is_preserved_and_mirrored(self):
        html = _doc('<p lang="fr">%s</p>' % FRENCH)
        xhtml, _issues = convert_html_to_xhtml(
            html, lang="es", tag_languages=False,
        )
        root = etree.fromstring(xhtml.encode("utf-8"))
        self.assertEqual(root.xpath("//*[local-name()='p']/@lang"), ["fr"])
        self.assertEqual(
            root.xpath(
                "//*[local-name()='p']/@xml:lang",
                namespaces={"xml": "http://www.w3.org/XML/1998/namespace"},
            ),
            ["fr"],
        )

    def test_mixed_quote_is_stable_through_epub_conversion(self):
        body = (
            "<p>Como señala el autor, “%s”, la conclusión es provisional.</p>"
            % ENGLISH
        )
        tagged, _report = tag_html(_doc(body))
        xhtml, _issues = convert_html_to_xhtml(
            tagged, lang="es", tag_languages=True,
        )
        root = etree.fromstring(xhtml.encode("utf-8"))
        self.assertEqual(root.xpath("//*[local-name()='p']/@lang"), [])
        self.assertEqual(root.xpath("//*[local-name()='span']/@lang"), ["en"])
        self.assertEqual(
            root.xpath(
                "//*[local-name()='span']/@xml:lang",
                namespaces={"xml": "http://www.w3.org/XML/1998/namespace"},
            ),
            ["en"],
        )

    def test_html_does_not_get_xml_lang(self):
        out, _report = tag_html(_doc("<p>%s</p>" % ENGLISH))
        self.assertNotIn("xml:lang", out)

    def test_tag_tree_on_xhtml_uses_xhtml_namespace(self):
        ns = "http://www.w3.org/1999/xhtml"
        root = etree.Element("{%s}html" % ns, nsmap={None: ns})
        root.set("lang", "es")
        body = etree.SubElement(root, "{%s}body" % ns)
        p = etree.SubElement(body, "{%s}p" % ns)
        p.text = "Como dijo el autor, “%s”, y siguió." % ENGLISH
        tag_tree(root, "es")
        mirror_xml_lang(root)
        spans = root.xpath("//x:span", namespaces={"x": ns})
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].tag, "{%s}span" % ns)
        self.assertEqual(spans[0].get("lang"), "en")
        self.assertEqual(spans[0].get("{http://www.w3.org/XML/1998/namespace}lang"), "en")


if __name__ == "__main__":
    unittest.main()
