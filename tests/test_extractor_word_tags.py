"""Pruebas de la pasada léxica sobre los HTML del extractor."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import dictionary_manager as dm
from extractor import apply_word_tags_to_results


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_pair(root: Path, locale: str, words: list[str]) -> dict:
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


def _entry(code: str, locale: str, files: dict) -> dict:
    return {
        "code": code,
        "locale": locale,
        "name": code,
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


class TestExtractorWordTags(unittest.TestCase):
    def tearDown(self):
        dm.clear_cache()

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_apply_word_tags_to_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xx = _write_pair(root, "xx_XX", ["el", "usa", "software"])
            yy = _write_pair(root, "yy_YY", ["paper", "machine", "learning"])
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "dictionaries": {
                            "xx": _entry("xx", "xx_XX", xx),
                            "yy": _entry("yy", "yy_YY", yy),
                        },
                    }
                ),
                encoding="utf-8",
            )
            html = (
                '<!DOCTYPE html><html lang="xx"><head><meta charset="utf-8">'
                "<title>Prueba</title></head><body><main><p>"
                "El paper usa machine learning."
                "</p></main></body></html>"
            )
            results = [{"filename": "cap.html", "html": html}]
            checked, tagged = apply_word_tags_to_results(
                results,
                "xx",
                ("yy",),
                {"word_dest": str(root)},
            )
            self.assertGreater(checked, 0)
            self.assertGreater(tagged, 0)
            self.assertEqual(results[0]["word_tagged"], tagged)
            self.assertIn('lang="yy"', results[0]["html"])
            self.assertIn("machine learning", results[0]["html"])


if __name__ == "__main__":
    unittest.main()
