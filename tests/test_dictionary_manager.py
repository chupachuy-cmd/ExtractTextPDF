"""Pruebas del gestor de diccionarios Hunspell (fase 1)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import dictionary_manager as dm


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_pair(
    root: Path,
    locale: str,
    words: list[str],
    *,
    license_text: str = "Licencia de prueba",
) -> dict[str, str]:
    folder = root / locale
    folder.mkdir(parents=True, exist_ok=True)
    aff = folder / ("%s.aff" % locale)
    dic = folder / ("%s.dic" % locale)
    aff.write_text("SET UTF-8\n", encoding="utf-8")
    dic.write_text(
        "%d\n%s\n" % (len(words), "\n".join(words)),
        encoding="utf-8",
    )
    license_path = folder / "LICENSE.txt"
    license_path.write_text(license_text, encoding="utf-8")
    return {
        "aff": aff,
        "dic": dic,
        "license": license_path,
        "aff_hash": _sha(aff.read_bytes()),
        "dic_hash": _sha(dic.read_bytes()),
    }


def _manifest_entry(
    code: str,
    locale: str,
    files: dict[str, str],
) -> dict:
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


def _write_manifest(root: Path, entries: dict[str, dict]) -> None:
    (root / "manifest.json").write_text(
        json.dumps(
            {"schema": 1, "dictionaries": entries},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


class TestDictionaryManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.xx = _write_pair(self.root, "xx_XX", ["hola", "mundo"])
        self.yy = _write_pair(
            self.root, "yy_YY", ["paper", "machine", "Delius"]
        )
        self.zz = _write_pair(self.root, "zz_ZZ", ["paper"])
        _write_manifest(
            self.root,
            {
                "xx": _manifest_entry("xx", "xx_XX", self.xx),
                "yy": _manifest_entry("yy", "yy_YY", self.yy),
                "zz": _manifest_entry("zz", "zz_ZZ", self.zz),
            },
        )

    def tearDown(self):
        dm.clear_cache()
        self.tmp.cleanup()

    def test_available_and_status(self):
        installed = dm.available(self.root)
        self.assertEqual(sorted(installed), ["xx", "yy", "zz"])
        rows = dm.status(self.root)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["locale"], "xx_XX")

    def test_resolve_exact_base_and_unknown(self):
        self.assertEqual(dm.resolve("xx", self.root).locale, "xx_XX")
        self.assertEqual(dm.resolve("xx-YY", self.root).locale, "xx_XX")
        self.assertEqual(dm.resolve("XX_XX", self.root).locale, "xx_XX")
        self.assertIsNone(dm.resolve("qq", self.root))
        self.assertIsNone(dm.resolve("../evil", self.root))

    def test_verify_ok_and_corrupt(self):
        self.assertEqual(dm.verify(dest=self.root), [])
        self.yy["dic"].write_text("2\npaper\ncorrupta\n", encoding="utf-8")
        problems = dm.verify("yy", self.root)
        self.assertTrue(any("hash distinto" in problem for problem in problems))

    def test_manifest_does_not_escape_directory(self):
        entry = _manifest_entry("xx", "xx_XX", self.xx)
        entry["aff"] = "../evil.aff"
        _write_manifest(self.root, {"xx": entry})
        self.assertNotIn("xx", dm.available(self.root))

    def test_fallback_scan_without_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_pair(root, "qq_QQ", ["uno"])
            installed = dm.available(root)
            self.assertIn("qq", installed)
            self.assertEqual(installed["qq"].version, "local")

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_known_word_and_case_variants(self):
        self.assertTrue(dm.known_word("xx", "hola", self.root))
        self.assertTrue(dm.known_word("xx", "Hola", self.root))
        self.assertFalse(dm.known_word("xx", "otro", self.root))
        self.assertTrue(dm.known_word("yy", "paper", self.root))
        self.assertFalse(dm.known_word("xx", "paper", self.root))

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_classify_word_is_conservative(self):
        self.assertEqual(
            dm.classify_word("paper", "xx", ("yy",), self.root),
            "yy",
        )
        self.assertIsNone(
            dm.classify_word("paper", "xx", ("yy", "zz"), self.root)
        )
        self.assertIsNone(
            dm.classify_word("hola", "xx", ("yy",), self.root)
        )
        self.assertIsNone(
            dm.classify_word("desconocida", "xx", ("yy",), self.root)
        )

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_lexicon_hits_classify_and_proper_nouns(self):
        lexicon = dm.Lexicon("xx", ("yy", "zz"), self.root)
        self.assertTrue(lexicon.available)
        self.assertEqual(lexicon.hits("paper"), frozenset({"yy", "zz"}))
        self.assertEqual(lexicon.hits("machine"), frozenset({"yy"}))
        self.assertEqual(lexicon.hits("hola"), frozenset())
        self.assertEqual(lexicon.classify("machine"), "yy")
        self.assertIsNone(lexicon.classify("paper"))
        self.assertTrue(lexicon.is_proper_noun("Delius"))
        self.assertFalse(lexicon.is_proper_noun("Paper"))

    def test_ignore_words_file(self):
        self.assertFalse(dm.ignore_words("xx", self.root))
        self.assertTrue(dm.add_ignore_word("xx", "machine", self.root))
        self.assertFalse(dm.add_ignore_word("xx", "Machine", self.root))
        self.assertIn("machine", dm.ignore_words("xx", self.root))
        lexicon = dm.Lexicon("xx", ("yy",), self.root)
        self.assertTrue(lexicon.is_ignored("Machine"))

    def test_custom_words(self):
        self.assertFalse(dm.known_word("xx", "termino", self.root))
        self.assertTrue(dm.add_custom_word("xx", "termino", self.root))
        self.assertFalse(dm.add_custom_word("xx", "Termino", self.root))
        self.assertTrue(dm.known_word("xx", "termino", self.root))
        self.assertIn("termino", dm.custom_words("xx", self.root))

    def test_describe_is_readable(self):
        text = dm.describe(self.root)
        self.assertIn("xx (xx_XX)", text)
        self.assertIn("Diccionarios en", text)


if __name__ == "__main__":
    unittest.main()
