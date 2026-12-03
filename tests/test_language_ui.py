"""Pruebas de las utilidades de panel para idioma (fase 3)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import dictionary_manager as dm
import language_ui as lui
from language_tagger import TagOptions


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_pair(root: Path, locale: str, words: list[str]) -> dict[str, str]:
    folder = root / locale
    folder.mkdir(parents=True, exist_ok=True)
    aff = folder / ("%s.aff" % locale)
    dic = folder / ("%s.dic" % locale)
    aff.write_text("SET UTF-8\n", encoding="utf-8")
    dic.write_text(
        "%d\n%s\n" % (len(words), "\n".join(words)), encoding="utf-8"
    )
    (folder / "LICENSE.txt").write_text("Prueba\n", encoding="utf-8")
    return {
        "aff_hash": _sha(aff.read_bytes()),
        "dic_hash": _sha(dic.read_bytes()),
    }


def _entry(code: str, locale: str, files: dict[str, str]) -> dict:
    return {
        "code": code,
        "locale": locale,
        "name": "Prueba %s" % code,
        "version": "test",
        "license": "MIT",
        "license_file": "%s/LICENSE.txt" % locale,
        "aff": "%s/%s.aff" % (locale, locale),
        "dic": "%s/%s.dic" % (locale, locale),
        "sha256": {
            "%s.aff" % locale: files["aff_hash"],
            "%s.dic" % locale: files["dic_hash"],
        },
        "source": "test",
        "installed_at": "2026-01-01T00:00:00+00:00",
        "words": None,
    }


def _html(lang: str, body: str) -> str:
    return (
        '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">'
        "<title>Prueba</title></head><body><main><p>%s</p></main>"
        "</body></html>" % (lang, body)
    )


class TestLanguageUi(unittest.TestCase):
    def test_mode_options_and_ignore_words(self):
        options = lui.mode_options("Conservador", "paper, marketing\nsoftware")
        self.assertEqual(options["word_ignore"], frozenset(
            {"paper", "marketing", "software"}
        ))
        self.assertGreater(options["word_min_freq"], 3.0)

        tag_options = lui.build_tag_options(
            "es",
            ("en", "fr"),
            tag_words=True,
            tag_phrases=False,
            mode="Normal",
            ignore_text="paper",
        )
        self.assertTrue(tag_options.tag_words)
        self.assertFalse(tag_options.tag_phrases)
        self.assertEqual(tag_options.word_ignore, frozenset({"paper"}))

    def test_detect_folder_language_from_html_lang(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.html").write_text(
                _html("es", "Texto de prueba."), encoding="utf-8"
            )
            (root / "b.html").write_text(
                _html("es", "Otro texto."), encoding="utf-8"
            )
            language, confidence, origin = lui.detect_folder_language(root)
            self.assertEqual(language, "es")
            self.assertEqual(origin, "html")
            self.assertAlmostEqual(confidence, 1.0)

    def test_detect_folder_language_without_lang(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.html").write_text(
                "<!DOCTYPE html><html><head><title>x</title></head><body>"
                "<p>This is a sufficiently long English text about software "
                "systems, machine learning and previous studies. The evidence "
                "is consistent and the results are clear for the reader.</p>"
                "</body></html>",
                encoding="utf-8",
            )
            language, confidence, origin = lui.detect_folder_language(root)
            if origin == "lingua":
                self.assertEqual(language, "en")
                self.assertGreater(confidence, 0.5)

    def test_detect_pdf_language(self):
        try:
            import pymupdf
        except Exception:  # noqa: BLE001
            self.skipTest("PyMuPDF no disponible")
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            "This is a sufficiently long English text about machine learning, "
            "software systems and previous studies. The results are clear.",
        )
        data = doc.tobytes()
        doc.close()
        language, confidence = lui.detect_pdf_language(data)
        if language:
            self.assertEqual(language, "en")
            self.assertGreater(confidence, 0.5)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_preview_and_apply_word_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dict_root = root / "dicts"
            files_xx = _write_pair(dict_root, "xx_XX", ["el", "usa", "software"])
            files_yy = _write_pair(dict_root, "yy_YY", ["paper", "machine", "learning"])
            (dict_root / "manifest.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "dictionaries": {
                            "xx": _entry("xx", "xx_XX", files_xx),
                            "yy": _entry("yy", "yy_YY", files_yy),
                        },
                    }
                ),
                encoding="utf-8",
            )
            folder = root / "book"
            folder.mkdir()
            target = folder / "cap.html"
            target.write_text(
                _html("xx", "El <em>paper</em> usa machine learning."),
                encoding="utf-8",
            )
            options = TagOptions(
                candidates=("yy",),
                tag_words=True,
                word_dest=str(dict_root),
            )

            preview = lui.preview_word_tags(folder, "xx", options)
            self.assertTrue(preview["available"])
            self.assertGreater(preview["tagged"], 0)
            texts = {row["Texto"] for row in preview["rows"]}
            self.assertIn("paper", texts)
            self.assertIn("machine learning", texts)

            changed, tags = lui.apply_word_tags(folder, "xx", options)
            self.assertEqual(changed, 1)
            self.assertGreater(tags, 0)
            output = target.read_text(encoding="utf-8")
            self.assertIn('lang="yy"', output)
            self.assertIn("machine learning", output)

            changed_again, tags_again = lui.apply_word_tags(
                folder, "xx", options
            )
            self.assertEqual((changed_again, tags_again), (0, 0))


if __name__ == "__main__":
    unittest.main()
