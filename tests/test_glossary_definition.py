"""Pruebas del glosario EPUB enriquecido con definiciones y fuentes (Fase 3)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from lxml import html as lxml_html

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import acronyms  # noqa: E402
from ui_labels import ui_label  # noqa: E402


class TestGlossaryDefinitionHtml(unittest.TestCase):
    def test_definition_and_sources_rendered_and_escaped(self):
        entries = {"TLS": "Transport Layer Security"}
        records = {
            "TLS": {
                "expansion": "Transport Layer Security",
                "language": "en",
                "glossary": True,
                "definition": {
                    "text": "Protocolo <seguro> & r\u00e1pido.",
                    "sources": [
                        {"text": "NIST SP 800-52"},
                        {"text": "NIST SP 800-52"},
                        {"text": "NISTIR 7711"},
                        {"text": "CNSSI 4009-2022"},
                    ],
                },
            }
        }
        html = acronyms.build_glossary_html(
            entries, ["TLS"], language="es", records=records, css_href=None
        )
        self.assertIn(
            '<dd lang="en">Transport Layer Security '
            '<span class="definicion">Protocolo &lt;seguro&gt; &amp; r\u00e1pido.</span> '
            '<span class="fuente">Fuente: NIST SP 800-52; NISTIR 7711; CNSSI 4009-2022</span>'
            "</dd>",
            html,
        )
        self.assertNotIn("<seguro>", html)
        root = lxml_html.fromstring(html)
        self.assertEqual(acronyms.abbr_validation_issues(root), [])

    def test_english_label_and_string_definition(self):
        entries = {"API": "Application Programming Interface"}
        records = {
            "API": {
                "expansion": "Application Programming Interface",
                "language": "en",
                "glossary": True,
                "definition": "A system access point.",
                "definition_sources": ["NISTIR 5153", {"text": "NISTIR 5153"}],
            }
        }
        html = acronyms.build_glossary_html(
            entries, ["API"], language="en", records=records, css_href=None
        )
        self.assertIn(
            '<span class="definicion">A system access point.</span> '
            '<span class="fuente">Source: NISTIR 5153</span>',
            html,
        )

    def test_without_definition_keeps_original_markup(self):
        entries = {"WHO": "World Health Organization"}
        records = {
            "WHO": {
                "expansion": "World Health Organization",
                "language": "en",
                "glossary": True,
            }
        }
        html = acronyms.build_glossary_html(
            entries, ["WHO"], language="es", records=records, css_href=None
        )
        self.assertIn('<dd lang="en">World Health Organization</dd>', html)
        self.assertNotIn('class="definicion"', html)
        self.assertNotIn('class="fuente"', html)

    def test_definition_without_sources(self):
        entries = {"ACK": "Acknowledgement"}
        records = {
            "ACK": {
                "expansion": "Acknowledgement",
                "glossary": True,
                "definition": {"text": "Confirmaci\u00f3n de recibo.", "sources": []},
            }
        }
        html = acronyms.build_glossary_html(
            entries, ["ACK"], language="es", records=records, css_href=None
        )
        self.assertIn('<span class="definicion">Confirmaci\u00f3n de recibo.</span>', html)
        self.assertNotIn('class="fuente"', html)

    def test_empty_or_missing_definition_is_ignored(self):
        entries = {"X": "Equis"}
        for record in (
            {"expansion": "Equis", "definition": {}},
            {"expansion": "Equis", "definition": {"text": "  ", "sources": ["NIST"]}},
            {"expansion": "Equis", "definition": None},
        ):
            html = acronyms.build_glossary_html(
                entries, ["X"], language="es", records={"X": record}, css_href=None
            )
            self.assertIn("<dd>Equis</dd>", html)
            self.assertNotIn('class="definicion"', html)

    def test_glossary_source_labels(self):
        self.assertEqual(ui_label("es", "glossary_source"), "Fuente")
        self.assertEqual(ui_label("en", "glossary_source"), "Source")
        self.assertEqual(ui_label("fr", "glossary_source"), "Source")
        self.assertEqual(ui_label("de", "glossary_source"), "Quelle")
        self.assertEqual(ui_label("xx", "glossary_source"), "Fuente")

    def test_real_domain_definition_renders(self):
        domain_path = ROOT / "acronyms" / "domains" / "nist-csrc.json"
        if not domain_path.is_file():
            self.skipTest("Aún no se generó el dominio curado")
        domain = json.loads(domain_path.read_text(encoding="utf-8"))
        with_def = [
            (key, entry)
            for key, entry in domain["entries"].items()
            if entry.get("definition")
        ]
        if not with_def:
            self.skipTest("El dominio aún no tiene definiciones")
        key, entry = with_def[0]
        html = acronyms.build_glossary_html(
            {key: entry["expansion"]},
            [key],
            language="es",
            records={key: entry},
            css_href=None,
        )
        definition_text = entry["definition"]["text"]
        self.assertIn(definition_text, html)
        self.assertIn(entry["definition"]["sources"][0]["text"], html)
        self.assertIn("Fuente:", html)
        root = lxml_html.fromstring(html)
        self.assertEqual(acronyms.abbr_validation_issues(root), [])


if __name__ == "__main__":
    unittest.main()
