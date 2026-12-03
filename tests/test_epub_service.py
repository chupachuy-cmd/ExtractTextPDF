"""Pruebas del servicio de construcción de EPUB (sin Streamlit)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from epub_builder import analyze_folder
from epub_service import EpubBuildError, EpubBuildOptions, build_epub


def _book_folder(root: Path) -> Path:
    folder = root / "libro"
    folder.mkdir()
    (folder / "cap.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
        "<p>Texto de prueba.</p></article></main></body></html>",
        encoding="utf-8",
    )
    return folder


class TestEpubService(unittest.TestCase):
    def test_builds_epub_without_streamlit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _book_folder(root)
            book = analyze_folder(source)
            book.title = "Prueba"
            book.creators = ["Autor"]
            options = EpubBuildOptions(
                out_dir=root / "salida_epub",
                epub_path=root / "salida.epub",
                save_disk=False,
                epubcheck=False,
            )
            result = build_epub(book, options)
            self.assertTrue(result.epub.startswith(b"PK"))
            self.assertTrue(result.folder_zip.startswith(b"PK"))
            self.assertEqual(result.epub_name, "salida.epub")
            self.assertEqual(result.documents, 1)
            self.assertFalse(result.saved)
            self.assertEqual(result.metadata["title"], "Prueba")
            self.assertFalse(options.out_dir.exists())

    def test_existing_output_requires_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _book_folder(root)
            out_dir = root / "salida_epub"
            out_dir.mkdir()
            book = analyze_folder(source)
            book.title = "Prueba"
            options = EpubBuildOptions(
                out_dir=out_dir,
                epub_path=root / "salida.epub",
                save_disk=True,
                overwrite=False,
                epubcheck=False,
            )
            with self.assertRaises(EpubBuildError):
                build_epub(book, options)

    def test_saves_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _book_folder(root)
            book = analyze_folder(source)
            book.title = "Prueba"
            options = EpubBuildOptions(
                out_dir=root / "salida_epub",
                epub_path=root / "salida.epub",
                save_disk=True,
                overwrite=True,
                epubcheck=False,
            )
            result = build_epub(book, options)
            self.assertTrue(result.saved)
            self.assertTrue(options.epub_path.is_file())
            self.assertTrue(options.out_dir.is_dir())


if __name__ == "__main__":
    unittest.main()
