"""Pruebas de la pasada léxica por palabra (fase 2)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from lxml import etree

import dictionary_manager as dm
import word_language as wl
from language_tagger import TagOptions, mirror_xml_lang, tag_html, tag_tree
from word_language import WordRules, lexical_segments


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_pair(root: Path, locale: str, words: list[str]) -> dict[str, str]:
    folder = root / locale
    folder.mkdir(parents=True, exist_ok=True)
    aff = folder / ("%s.aff" % locale)
    dic = folder / ("%s.dic" % locale)
    aff.write_text("SET UTF-8\n", encoding="utf-8")
    dic.write_text(
        "%d\n%s\n" % (len(words), "\n".join(words)),
        encoding="utf-8",
    )
    (folder / "LICENSE.txt").write_text("Prueba\n", encoding="utf-8")
    return {
        "aff": aff,
        "dic": dic,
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


def _write_manifest(root: Path, entries: dict[str, dict]) -> None:
    (root / "manifest.json").write_text(
        json.dumps(
            {"schema": 1, "dictionaries": entries},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


BASE_WORDS = [
    "el", "la", "es", "usa", "cita", "autor", "como", "dice",
    "luego", "son", "claros", "software", "libre", "resultados",
    "estudios", "previos", "sobre", "tema", "obra", "de", "un", "una",
]
EN_WORDS = [
    "paper", "machine", "learning", "the", "results", "consistency",
    "is", "are", "clear", "Delius", "Coffe", "arabica", "porter",
    "Porter",
]
FR_WORDS = ["machine", "important", "bonjour", "est", "le", "la"]


class TestWordLanguage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.xx = _write_pair(self.root, "xx_XX", BASE_WORDS)
        self.yy = _write_pair(self.root, "yy_YY", EN_WORDS)
        self.zz = _write_pair(self.root, "zz_ZZ", FR_WORDS)
        _write_manifest(
            self.root,
            {
                "xx": _entry("xx", "xx_XX", self.xx),
                "yy": _entry("yy", "yy_YY", self.yy),
                "zz": _entry("zz", "zz_ZZ", self.zz),
            },
        )
        self.lexicon = dm.Lexicon("xx", ("yy", "zz"), self.root)

    def tearDown(self):
        dm.clear_cache()
        self.tmp.cleanup()

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_single_word_and_group(self):
        result = lexical_segments(
            "El paper usa machine learning.", self.lexicon
        )
        tagged = [
            (segment, lang)
            for segment, lang in result.segments
            if lang
        ]
        self.assertEqual(
            tagged,
            [("paper", "yy"), ("machine learning", "yy")],
        )
        self.assertEqual(result.tagged, 3)
        self.assertGreater(result.checked, 3)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_ambiguous_single_word_is_not_tagged(self):
        result = lexical_segments("machine", self.lexicon)
        self.assertFalse(result.tagged)

        # "machine" es ambiguo, pero "learning" solo existe en yy.
        result = lexical_segments("machine de learning", self.lexicon)
        tagged = [
            (segment, lang) for segment, lang in result.segments if lang
        ]
        self.assertEqual(tagged, [("learning", "yy")])

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_base_words_are_not_tagged(self):
        result = lexical_segments(
            "El software libre y los resultados previos.", self.lexicon
        )
        self.assertFalse(result.tagged)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_capitalization_and_acronyms(self):
        # A mitad de frase se supone nombre propio.
        self.assertFalse(
            lexical_segments("El Paper es libre.", self.lexicon).tagged
        )
        # Al inicio de frase sí se comprueba.
        result = lexical_segments("Paper results are clear.", self.lexicon)
        self.assertTrue(result.tagged)
        self.assertEqual(
            [lang for _segment, lang in result.segments if lang],
            ["yy"],
        )
        # Siglas y mayúsculas internas.
        self.assertFalse(
            lexical_segments("NASA iPhone Shannon", self.lexicon).tagged
        )

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_proper_nouns_are_not_tagged(self):
        self.assertTrue(self.lexicon.is_proper_noun("Delius"))
        self.assertFalse(self.lexicon.is_proper_noun("Paper"))
        result = lexical_segments("Delius results", self.lexicon)
        tagged = [segment for segment, lang in result.segments if lang]
        self.assertEqual(tagged, ["results"])

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_urls_and_emails_are_masked(self):
        text = (
            "Visita https://example.com/paper y escribe a "
            "paper@example.com; el paper es bueno."
        )
        result = lexical_segments(text, self.lexicon)
        tagged = [segment for segment, lang in result.segments if lang]
        self.assertEqual(tagged, ["paper"])

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_ignore_words(self):
        rules = WordRules(ignore_words=frozenset({"paper"}))
        self.assertFalse(
            lexical_segments("El paper es libre.", self.lexicon, rules).tagged
        )

        dm.add_ignore_word("xx", "machine", self.root)
        lexicon = dm.Lexicon("xx", ("yy", "zz"), self.root)
        result = lexical_segments("machine learning", lexicon)
        tagged = [segment for segment, lang in result.segments if lang]
        self.assertEqual(tagged, ["learning"])

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_min_run(self):
        rules = WordRules(min_run=2)
        self.assertFalse(
            lexical_segments("paper", self.lexicon, rules).tagged
        )
        result = lexical_segments("the paper", self.lexicon, rules)
        self.assertEqual(
            [segment for segment, lang in result.segments if lang],
            ["the paper"],
        )

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_frequency_filters_single_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = _write_pair(root, "es_ES", ["hola"])
            candidate = _write_pair(
                root, "en_US", ["paper", "buckling", "fibrosis"]
            )
            _write_manifest(
                root,
                {
                    "es": _entry("es", "es_ES", base),
                    "en": _entry("en", "en_US", candidate),
                },
            )
            lexicon = dm.Lexicon("es", ("en",), root)
            scores = {
                ("paper", "es"): 3.4,
                ("paper", "en"): 5.0,
                ("buckling", "es"): 0.0,
                ("buckling", "en"): 2.6,
                ("fibrosis", "es"): 2.9,
                ("fibrosis", "en"): 3.2,
            }
            original_zipf = wl._zipf_frequency
            original_languages = wl._WF_LANGUAGES
            wl._zipf_frequency = (
                lambda word, language: scores.get((word.lower(), language), 0.0)
            )
            wl._WF_LANGUAGES = frozenset({"es", "en"})
            wl.clear_frequency_cache()
            try:
                result = lexical_segments(
                    "paper buckling fibrosis", lexicon
                )
                tagged = [
                    segment for segment, lang in result.segments if lang
                ]
                self.assertEqual(tagged, ["paper"])

                result = lexical_segments(
                    "paper buckling fibrosis",
                    lexicon,
                    WordRules(use_frequency=False),
                )
                self.assertEqual(result.tagged, 3)
            finally:
                wl._zipf_frequency = original_zipf
                wl._WF_LANGUAGES = original_languages
                wl.clear_frequency_cache()

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_missing_base_dictionary(self):
        empty = dm.Lexicon("qq", ("yy",), self.root)
        self.assertFalse(empty.available)
        self.assertFalse(lexical_segments("paper", empty).changed)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_tag_html_with_words_is_idempotent(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><article>"
            "<p>El <em>paper</em> usa machine learning y software libre.</p>"
            "</article></main></body></html>"
        )
        options = TagOptions(
            candidates=("yy", "zz"),
            tag_words=True,
            word_dest=str(self.root),
        )
        output, report = tag_html(html, "xx", options=options)
        root = etree.HTML(output)
        self.assertEqual(
            root.xpath("//em/@lang", smart_strings=False), ["yy"]
        )
        spans = root.xpath("//span[@lang='yy']")
        self.assertEqual(len(spans), 1)
        self.assertIn("machine learning", "".join(spans[0].itertext()))
        self.assertNotIn("software", "".join(spans[0].itertext()))
        self.assertGreater(report.words_tagged, 0)

        again, report2 = tag_html(output, "xx", options=options)
        self.assertEqual(again, output)
        self.assertEqual(report2.tags, [])

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_italic_scientific_names_are_skipped(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main>"
            "<p>El café <em>Coffe arabica</em> y el <em>paper machine</em>."
            "</p></main></body></html>"
        )
        options = TagOptions(
            candidates=("yy", "zz"),
            tag_words=True,
            word_dest=str(self.root),
        )
        output, _report = tag_html(html, "xx", options=options)
        root = etree.HTML(output)
        tagged = root.xpath("//em[@lang='yy']")
        self.assertEqual(len(tagged), 1)
        self.assertIn("paper machine", "".join(tagged[0].itertext()))
        self.assertFalse(root.xpath("//em[contains(., 'Coffe')]/@lang"))

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_table_cells_are_skipped(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><table><tr>"
            "<td>Coffe arabica</td><td>paper machine</td>"
            "</tr></table></main></body></html>"
        )
        options = TagOptions(
            candidates=("yy", "zz"),
            tag_words=True,
            word_dest=str(self.root),
        )
        output, report = tag_html(html, "xx", options=options)
        self.assertFalse(report.tags)
        self.assertEqual(output, html)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_citation_authors_are_skipped(self):
        self.assertFalse(self.lexicon.is_proper_noun("Porter"))
        result = lexical_segments(
            "Porter (1990) sostiene que el resultado es claro.",
            self.lexicon,
        )
        self.assertFalse(result.tagged)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_bibliography_is_never_tagged(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main>"
            '<div class="bibliografia"><p>paper machine learning</p></div>'
            "</main></body></html>"
        )
        options = TagOptions(
            candidates=("yy", "zz"),
            tag_words=True,
            word_dest=str(self.root),
        )
        output, report = tag_html(html, "xx", options=options)
        self.assertFalse(report.tags)
        self.assertEqual(output, html)

    @unittest.skipUnless(dm.spylls_available(), "spylls no instalado")
    def test_xhtml_mirrors_xml_lang(self):
        ns = "http://www.w3.org/1999/xhtml"
        root = etree.Element("{%s}html" % ns, nsmap={None: ns})
        root.set("lang", "xx")
        body = etree.SubElement(root, "{%s}body" % ns)
        paragraph = etree.SubElement(body, "{%s}p" % ns)
        paragraph.text = "El paper es claro."
        options = TagOptions(
            candidates=("yy",),
            tag_words=True,
            word_dest=str(self.root),
        )
        tag_tree(root, "xx", options=options, lexicon=self.lexicon)
        mirror_xml_lang(root)
        spans = root.xpath("//x:span", namespaces={"x": ns})
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].get("lang"), "yy")
        self.assertEqual(
            spans[0].get("{http://www.w3.org/XML/1998/namespace}lang"),
            "yy",
        )


if __name__ == "__main__":
    unittest.main()
