"""Prueba de humo del panel Streamlit sin navegador."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from streamlit.testing.v1 import AppTest
except Exception:  # pragma: no cover
    AppTest = None

ROOT = Path(__file__).resolve().parents[1]


def _write_book(folder: Path) -> None:
    (folder / "cap.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
        "<p>Texto de prueba.</p></article></main></body></html>",
        encoding="utf-8",
    )


@unittest.skipUnless(AppTest is not None, "Streamlit AppTest no disponible")
class TestAppSmoke(unittest.TestCase):
    def test_html_to_epub_panel_analyzes_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "libro"
            folder.mkdir()
            _write_book(folder)
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("html_to_epub").run()
            app.text_input[0].set_value(str(folder)).run()
            next(
                button
                for button in app.button
                if button.label == "Analizar carpeta"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub_book", app.session_state)
            self.assertIn("epub_detected_language", app.session_state)
            self.assertTrue(app.session_state["epub_detected_language"])

    def test_pdf_to_epub_direct_panel_renders(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
        app.run()
        self.assertEqual(app.selectbox[0].value, "pdf_to_epub")
        app.selectbox[0].set_value("pdf_to_epub").run()
        self.assertEqual(list(app.exception), [])
        self.assertTrue(any("PDF a EPUB accesible" in title.value for title in app.title))
        self.assertIn("pdf_language", app.session_state)
        self.assertIn("direct_tag_acronyms", app.session_state)


if __name__ == "__main__":
    unittest.main()
