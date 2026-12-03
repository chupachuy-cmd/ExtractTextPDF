"""Pruebas de citas / block quotes: <div class="cite">."""

from __future__ import annotations

import unittest

from normalizer import (
    _citation_author,
    _is_citation_text,
    _mark_citations,
    _render_block,
    _split_inline_citations,
)


def _block(text, size=12.0, font="MinionPro-Regular"):
    return {
        "lines": [{"spans": [{"text": text, "size": size, "font": font}]}],
        "bbox": (0, 0, 100, 20),
    }


ALLENDE = (
    "“La salud no se impone, se construye con la gente, desde sus realidades, "
    "desde sus historias.”"
)


class TestCitationRules(unittest.TestCase):
    def test_allende_quote_is_citation(self):
        self.assertTrue(_is_citation_text(ALLENDE))

    def test_short_quote_is_not_citation(self):
        self.assertFalse(_is_citation_text("“La salud”"))

    def test_search_query_is_not_citation(self):
        self.assertFalse(
            _is_citation_text(
                '“Práctica docente” OR “Teaching practice” OR “Innovación educativa”'
            )
        )

    def test_authors(self):
        self.assertEqual(_citation_author("Salvador Allende"), "Salvador Allende")
        self.assertEqual(_citation_author("Trabajador:"), "Trabajador:")
        self.assertEqual(
            _citation_author("(Martina, comunicación personal, Ciudad de México)"),
            "(Martina, comunicación personal, Ciudad de México)",
        )
        self.assertEqual(
            _citation_author("en Tribuna de la Bahía, 1994."),
            "en Tribuna de la Bahía, 1994.",
        )
        self.assertIsNone(
            _citation_author(
                "De esta manera, se puede visualizar mediante el análisis del discurso"
            )
        )

    def test_mark_quote_with_author_after(self):
        blocks = [_block(ALLENDE, 10.5), _block("Salvador Allende", 9.5)]
        marked, kinds = _mark_citations(blocks, ["paragraph", "paragraph"], 12.0)
        self.assertEqual(kinds, ["cite", "skip"])
        self.assertEqual(marked[0]["_citation"]["after"], "Salvador Allende")

    def test_mark_quote_with_speaker_before_does_not_steal_next_label(self):
        blocks = [
            _block("Trabajador:", 12.0, "MinionPro-Bold"),
            _block("“%s”" % ("texto de la entrevista " * 8), 12.0, "MinionPro-It"),
            _block("Líder sindical independiente:", 12.0, "MinionPro-Bold"),
            _block("“%s”" % ("otra respuesta " * 10), 12.0, "MinionPro-It"),
        ]
        marked, kinds = _mark_citations(
            blocks, ["paragraph", "paragraph", "paragraph", "paragraph"], 12.0
        )
        self.assertEqual(kinds[0], "skip")
        self.assertEqual(kinds[1], "cite")
        self.assertIsNone(marked[1]["_citation"]["after"])
        self.assertEqual(kinds[2], "skip")
        self.assertEqual(kinds[3], "cite")
        self.assertEqual(marked[3]["_citation"]["before"], "Líder sindical independiente:")

    def test_short_quote_without_author_is_not_marked(self):
        blocks = [_block("“La igualdad debe ser inclusiva”", 7.5)]
        _marked, kinds = _mark_citations(blocks, ["paragraph"], 7.5)
        self.assertEqual(kinds, ["paragraph"])

    def test_render_citation(self):
        block = _block(ALLENDE, 10.5)
        block["_citation"] = {"before": None, "after": "Salvador Allende"}
        html = _render_block(block, "cite", {}, 12.0, "cap", None)[0]
        self.assertIn('<div class="cite">', html)
        self.assertIn('<p class="cite-text">', html)
        self.assertIn('<p class="cite-author">Salvador Allende</p>', html)

    def test_split_inline_citation_at_chapter_opening(self):
        quote = "“%s”" % ("Una cita suficientemente larga para el bloque. " * 2)
        frags = ['<p>%s — Martina</p>' % quote]
        out = _split_inline_citations(frags, opening_end=1)
        text = "".join(out)
        self.assertIn('<div class="cite">', text)
        self.assertIn('Martina', text)

    def test_inline_citation_inside_prose_stays_in_paragraph(self):
        quote = "“%s”" % ("Una cita suficientemente larga para el bloque. " * 2)
        frags = ['<p>Como dijo la informante: %s (Martina, comunicación personal, 2023).</p>' % quote]
        self.assertEqual(_split_inline_citations(frags, opening_end=1), frags)

    def test_inline_citation_after_chapter_opening_stays_in_paragraph(self):
        frags = [
            "<h2>Subtítulo</h2>\n",
            '<p>Regona et al. (2022) definen la ia como “%s” (§ 2.2).</p>'
            % ("las tareas que pueden operarse automáticamente " * 3),
        ]
        out = _split_inline_citations(frags, opening_end=0)
        self.assertEqual(out, frags)

    def test_mark_citations_outside_chapter_start(self):
        blocks = [_block(ALLENDE, 10.5), _block("Salvador Allende", 9.5)]
        _marked, kinds = _mark_citations(
            blocks, ["paragraph", "paragraph"], 12.0, chapter_start=False
        )
        self.assertEqual(kinds, ["paragraph", "paragraph"])

    def test_mark_citations_after_first_heading(self):
        blocks = [
            _block("Resumen", 14.0, "MinionPro-Bold"),
            _block(ALLENDE, 10.5),
            _block("Salvador Allende", 9.5),
        ]
        _marked, kinds = _mark_citations(
            blocks, ["heading", "paragraph", "paragraph"], 12.0, chapter_start=True
        )
        self.assertEqual(kinds, ["heading", "paragraph", "paragraph"])

    def test_short_inline_quote_stays_in_paragraph(self):
        frags = ['<p>La idea de “la vida cotidiana” aparece en el texto.</p>']
        self.assertEqual(_split_inline_citations(frags), frags)


if __name__ == "__main__":
    unittest.main()
