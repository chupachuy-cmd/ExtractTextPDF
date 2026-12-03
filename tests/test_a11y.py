"""Pruebas de accesibilidad de los HTML/XHTML generados."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from a11y_validate import validate_accessibility, validate_document
from epub_builder import analyze_folder, build_book

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "cc448"


@unittest.skipUnless(SOURCE.is_dir(), "Se necesita la muestra cc448")
class TestAccessibility(unittest.TestCase):
    def _build(self, tmp: Path) -> Path:
        book = analyze_folder(SOURCE)
        folder, _epub, _issues = build_book(
            book,
            tmp / "cc448_epub",
            tmp / "cc448.epub",
            overwrite=True,
        )
        return folder

    def test_built_epub_has_no_a11y_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._build(Path(tmp))
            issues = validate_accessibility(folder)
            errors = [i for i in issues if i.level == "error"]
            self.assertEqual(errors, [], "\n".join(i.message for i in errors))

    def test_tables_are_scoped_and_wrapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._build(Path(tmp))
            xhtml = (folder / "OEBPS" / "cc.448.01.xhtml").read_text(encoding="utf-8")
            self.assertIn("<main", xhtml)
            self.assertIn('scope="col"', xhtml)
            self.assertIn('class="table-scroll"', xhtml)
            self.assertIn('role="region"', xhtml)
            self.assertIn("aria-label=", xhtml)

    def test_notes_have_accessible_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._build(Path(tmp))
            xhtml = (folder / "OEBPS" / "cc.448.01.xhtml").read_text(encoding="utf-8")
            self.assertIn('aria-label="Notas"', xhtml)
            self.assertIn('aria-label="Ir a la nota 1"', xhtml)
            self.assertIn('aria-label="Volver a la referencia de la nota 1"', xhtml)

    def test_front_matter_has_h1(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._build(Path(tmp))
            for name in ("legales.xhtml", "disclaimer.xhtml"):
                text = (folder / "OEBPS" / name).read_text(encoding="utf-8")
                self.assertIn("<h1", text, name)

    def test_validator_flags_missing_alt_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.xhtml"
            path.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml" lang="es">'
                "<head><title>Prueba</title></head><body>"
                "<p><img src=\"x.png\"/></p>"
                "<table><tr><td>1</td><td>2</td></tr></table>"
                '<p><a href="#nota-1">1</a></p>'
                "</body></html>",
                encoding="utf-8",
            )
            issues = validate_document(path)
            messages = " ".join(i.message for i in issues)
            self.assertIn("alt", messages)
            self.assertIn("caption", messages)
            self.assertIn("main", messages)
            self.assertIn("ambiguo", messages)
