"""Pruebas del marcado `<abbr>` con siglas aprobadas."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lxml import html

from acronyms import (
    abbr_validation_issues,
    build_glossary_html,
    find_unapproved_candidates,
    load_entries,
    load_entry_records,
    tag_html,
    tag_html_files,
)
from extractor import apply_acronym_tags_to_results

ENTRIES = {
    "UNAM": "Universidad Nacional Autónoma de México",
    "INEGI": "Instituto Nacional de Estadística y Geografía",
}


class TestAcronymTagging(unittest.TestCase):
    def _tag(self, body: str):
        source = '<!DOCTYPE html><html lang="es"><body><main>%s</main></body></html>' % body
        return tag_html(source, ENTRIES)

    def test_first_occurrence_only(self):
        out, report = self._tag("<p>La UNAM y la UNAM.</p><p>Otra UNAM.</p>")
        root = html.fromstring(out)
        self.assertEqual(len(root.xpath("//abbr")), 1)
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["applied"], {"UNAM": 1})

    def test_title_and_data_attribute(self):
        out, _report = self._tag("<p>La UNAM.</p>")
        root = html.fromstring(out)
        abbr = root.xpath("//abbr")[0]
        self.assertEqual(abbr.get("title"), ENTRIES["UNAM"])
        self.assertEqual(abbr.get("data-acronym"), "UNAM")
        self.assertEqual(abbr.text, "UNAM")

    def test_skips_links_code_bibliography_and_existing_abbr(self):
        body = (
            '<p><a href="#">UNAM</a></p>'
            "<p><code>UNAM</code></p>"
            '<div class="bibliografia"><p>UNAM</p></div>'
            '<p><abbr title="x">UNAM</abbr></p>'
            "<p>La UNAM sí.</p>"
        )
        out, report = self._tag(body)
        root = html.fromstring(out)
        self.assertEqual(len(root.xpath("//abbr")), 1)
        self.assertEqual(report["total"], 0)
        self.assertEqual(root.xpath("//abbr")[0].text, "UNAM")

    def test_idempotent(self):
        first, _report = self._tag("<p>La UNAM y el INEGI.</p>")
        second, report = tag_html(first, ENTRIES)
        self.assertEqual(report["total"], 0)
        self.assertEqual(first.count("<abbr"), second.count("<abbr"))

    def test_book_override(self):
        entries = load_entries("acronyms/global.json", "acronyms/books/cc448.json")
        self.assertEqual(entries["IC"], "intervalo de confianza")
        self.assertNotEqual(entries.get("IC"), "Ingeniería Civil")

    def test_pipeline_applies_acronyms(self):
        results = [
            {"filename": "cap1.html", "html": "<p>La UNAM y el INEGI.</p>"},
        ]
        summary = apply_acronym_tags_to_results(results, book_key="cc448")
        self.assertEqual(summary["total"], 2)
        self.assertIn("<abbr", results[0]["html"])
        self.assertEqual(results[0]["acronyms"]["total"], 2)

    def test_url_in_same_paragraph_does_not_block_acronym(self):
        source = (
            '<!DOCTYPE html><html lang="es"><body><main><p>La UNAM publicó '
            "en https://example.org/UNAM el informe.</p></main></body></html>"
        )
        out, report = tag_html(source, ENTRIES)
        root = html.fromstring(out)
        self.assertEqual(len(root.xpath("//abbr")), 1)
        self.assertEqual(root.xpath("//abbr")[0].text, "UNAM")
        self.assertEqual(report["total"], 1)


class TestAcronymBookScope(unittest.TestCase):
    def test_first_occurrence_shared_across_files_and_glossary(self):
        entries = {
            "UNAM": ENTRIES["UNAM"],
            "IC": "intervalo de confianza",
            "WHO": "World Health Organization",
        }
        records = {
            "UNAM": {"expansion": entries["UNAM"], "language": "es"},
            "IC": {
                "expansion": entries["IC"],
                "language": "es",
                "glossary": False,
            },
            "WHO": {"expansion": entries["WHO"], "language": "en"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            one = folder / "cap1.html"
            two = folder / "cap2.html"
            one.write_text(
                '<!DOCTYPE html><html lang="es"><body><main>'
                "<p>La UNAM y el IC.</p></main></body></html>",
                encoding="utf-8",
            )
            two.write_text(
                '<!DOCTYPE html><html lang="es"><body><main>'
                "<p>La UNAM y la WHO.</p></main></body></html>",
                encoding="utf-8",
            )
            report = tag_html_files([one, two], entries)
            self.assertEqual(report["total"], 3)
            self.assertEqual(report["applied"], {"UNAM": 1, "IC": 1, "WHO": 1})
            self.assertEqual(report["changed"], 2)
            root1 = html.fromstring(one.read_text(encoding="utf-8"))
            root2 = html.fromstring(two.read_text(encoding="utf-8"))
            self.assertEqual([a.text for a in root1.xpath("//abbr")], ["UNAM", "IC"])
            self.assertEqual([a.text for a in root2.xpath("//abbr")], ["WHO"])
            # Segunda pasada: idempotente en el libro completo.
            again = tag_html_files([one, two], entries)
            self.assertEqual(again["total"], 0)

            glossary = build_glossary_html(
                entries, report["used"], language="es", records=records
            )
            self.assertIn('data-epub-type="glossary"', glossary)
            self.assertIn('role="doc-glossary"', glossary)
            self.assertIn(">UNAM</abbr>", glossary)
            self.assertIn(">WHO</abbr>", glossary)
            self.assertNotIn(">IC</abbr>", glossary)
            self.assertIn('<dd lang="en">World Health Organization</dd>', glossary)
            self.assertEqual(build_glossary_html(entries, [], records=records), "")

    def test_load_entry_records_precedence_book_domain_global(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "domains").mkdir()
            (base / "books").mkdir()
            global_path = base / "global.json"
            domain_path = base / "domains" / "salud.json"
            book_path = base / "books" / "obra.json"

            def write(path, key, expansion, status="approved"):
                path.write_text(
                    json.dumps(
                        {
                            "entries": {
                                key: {
                                    "expansion": expansion,
                                    "status": status,
                                }
                            }
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

            write(global_path, "IC", "Ingeniería Civil")
            write(domain_path, "IC", "Intervalo de confianza")
            write(book_path, "IC", "Índice de confianza")
            self.assertEqual(
                load_entries(global_path)["IC"], "Intervalo de confianza"
            )
            self.assertEqual(
                load_entries(global_path, book_path)["IC"], "Índice de confianza"
            )
            write(book_path, "IC", "No aprobada", status="proposed")
            self.assertEqual(
                load_entries(global_path, book_path)["IC"], "Intervalo de confianza"
            )


class TestAbbrValidation(unittest.TestCase):
    def test_abbr_validation_issues(self):
        source = (
            "<html><body>"
            '<p><abbr title="Universidad Nacional Autónoma de México">UNAM</abbr></p>'
            "<p><abbr>X</abbr></p>"
            '<p><a href="#"><abbr title="Otro">Y</abbr></a></p>'
            '<p><abbr title="UNAM">UNAM</abbr></p>'
            '<div class="bibliografia"><p><abbr title="Otra">Z</abbr></p></div>'
            "</body></html>"
        )
        root = html.fromstring(source)
        issues = abbr_validation_issues(root)
        messages = [message for _level, message in issues]
        self.assertTrue(any("sin atributo title" in m for m in messages))
        self.assertTrue(any("contexto prohibido (a)" in m for m in messages))
        self.assertTrue(any("contexto prohibido (bibliografia)" in m for m in messages))
        self.assertTrue(any("title igual al texto visible" in m for m in messages))

    def test_a11y_validator_flags_bad_abbr(self):
        from a11y_validate import validate_document

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "malo.html"
            path.write_text(
                '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
                "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
                "<p><abbr>UNAM</abbr></p></article></main></body></html>",
                encoding="utf-8",
            )
            issues = validate_document(path)
        self.assertTrue(
            any("abbr" in issue.message for issue in issues if issue.level == "error")
        )

    def test_epub_spec_validator_flags_bad_abbr(self):
        from epub_builder import analyze_folder, build_book
        from epub_spec_validate import validate_epub_spec

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "source"
            source.mkdir()
            (source / "index.html").write_text(
                '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
                "<title>Capítulo</title></head><body><main><article><h1>Capítulo</h1>"
                "<p>Texto de prueba.</p></article></main></body></html>",
                encoding="utf-8",
            )
            book = analyze_folder(source)
            folder, _epub, _issues = build_book(
                book, tmp_path / "out_epub", None, overwrite=True
            )
            xhtml = folder / "OEBPS" / "index.xhtml"
            xhtml.write_text(
                xhtml.read_text(encoding="utf-8").replace(
                    "<p>Texto de prueba.</p>", "<p><abbr>X</abbr></p>"
                ),
                encoding="utf-8",
            )
            issues = validate_epub_spec(folder)
        self.assertTrue(
            any(
                "abbr" in issue.message
                for issue in issues
                if issue.level == "error"
            )
        )


class TestAcronymCandidates(unittest.TestCase):
    def test_find_unapproved_candidates(self):
        texts = "La UNAM y ORCID aparecen. ORCID otra vez; ORCID y CO2. CO2."
        rows = find_unapproved_candidates(texts, {"UNAM"}, limit=5, min_count=2)
        names = [row["acronym"] for row in rows]
        self.assertIn("ORCID", names)
        self.assertNotIn("UNAM", names)


if __name__ == "__main__":
    unittest.main()
