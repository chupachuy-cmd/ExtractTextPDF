"""Pruebas del contrato estructural de HTML (Fase 1 del plan HTML)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from html_contract import validate_html_document, validate_html_folder


def _doc(body: str, *, head_extra: str = "", lang: str = "es") -> str:
    return (
        '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Prueba</title>%s</head><body>%s</body></html>"
        % (lang, head_extra, body)
    )


class TestHtmlContract(unittest.TestCase):
    def _validate(self, html: str):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.html"
            path.write_text(html, encoding="utf-8")
            return validate_html_document(path)

    def test_good_chapter(self):
        html = _doc(
            '<main id="contenido"><article><h1>Capítulo</h1>'
            "<p>Texto.</p><h2>Sección</h2><ul><li>Uno</li></ul>"
            "</article></main>"
        )
        issues = self._validate(html)
        self.assertEqual([i for i in issues if i.level == "error"], [])

    def test_missing_main(self):
        html = _doc("<article><h1>Capítulo</h1></article>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("<main>", messages)

    def test_two_h1(self):
        html = _doc("<main><article><h1>Uno</h1><h1>Dos</h1></article></main>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("exactamente un <h1>", messages)

    def test_heading_skip(self):
        html = _doc("<main><article><h1>Uno</h1><h3>Tres</h3></article></main>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("Salto de nivel", messages)

    def test_li_outside_list(self):
        html = _doc("<main><article><h1>Uno</h1><p><li>Suelto</li></p></article></main>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("lista semántica", messages)

    def test_section_without_name(self):
        html = _doc("<main><section><h1>Uno</h1></section></main>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertNotIn("sin aria-label", messages)

    def test_section_without_name_or_heading(self):
        html = _doc("<main><section><p>Texto</p></section></main>")
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("sin aria-label", messages)

    def test_duplicate_ids(self):
        html = _doc('<main><article><h1 id="x">Uno</h1><p id="x">Dos</p></article></main>')
        messages = " ".join(i.message for i in self._validate(html))
        self.assertIn("ID duplicado", messages)

    def test_missing_viewport_is_warning(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><title>Prueba</title></head>'
            "<body><main><article><h1>Uno</h1></article></main></body></html>"
        )
        issues = self._validate(html)
        self.assertTrue(any(i.level == "warning" and "viewport" in i.message for i in issues))

    def test_folder_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.html").write_text(
                _doc("<main><article><h1>A</h1></article></main>"),
                encoding="utf-8",
            )
            (folder / "b.html").write_text(
                _doc("<main><article><h1>B</h1></article></main>"),
                encoding="utf-8",
            )
            issues = validate_html_folder(folder)
            self.assertEqual([i for i in issues if i.level == "error"], [])

    def test_title_page_gets_aria_labelledby(self):
        from normalizer import _title_document

        html = _title_document(
            "Título",
            "title-page",
            '<h1 class="titulo-libro" id="titulo-libro">Título</h1>',
        )
        self.assertIn('aria-labelledby="titulo-libro"', html)
        self.assertIn('id="titulo-libro"', html)


if __name__ == "__main__":
    unittest.main()
