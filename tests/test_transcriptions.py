"""Pruebas de la regla de transcripciones (párrafo suelto vs. bloque).

Regla de captura:
* un párrafo transcripto suelto -> <p class="transcripcion">…</p>;
* dos o más consecutivos -> <div class="transcripcion"><p>…</p>…</div>.
"""

from __future__ import annotations

import unittest

from normalizer import (
    _group_transcription_paragraphs,
    _merge_transcription_continuations,
)


def _frag(text):
    return '<p class="transcripcion">%s</p>\n' % text


def _pagebreak(page):
    return (
        '<span data-epub-type="pagebreak" role="doc-pagebreak" '
        'aria-label="Página %d" id="pag-x-%d" title="%d"></span>'
        % (page, page, page)
    )


def _block(lines, x0s, size):
    """Bloque mínimo con líneas, sangrías y tamaño de fuente."""
    out_lines = []
    for text, x0 in zip(lines, x0s):
        out_lines.append({
            "bbox": (x0, 0.0, x0 + 300.0, 10.0),
            "spans": [{
                "text": text,
                "size": size,
                "font": "MinionPro-Regular",
                "bbox": (x0, 0.0, x0 + 300.0, 10.0),
            }],
        })
    return {
        "bbox": (min(x0s), 0.0, max(x0s) + 300.0, 10.0 * len(lines)),
        "lines": out_lines,
    }


class TestGroupTranscriptions(unittest.TestCase):
    def test_single_paragraph_keeps_p_class(self):
        frags = ["<p>Antes.</p>\n", _frag("Una cita."), "<p>Después.</p>\n"]
        self.assertEqual(_group_transcription_paragraphs(frags), frags)

    def test_two_consecutive_become_div(self):
        out = "".join(_group_transcription_paragraphs([_frag("Uno."), _frag("Dos.")]))
        self.assertIn('<div class="transcripcion">', out)
        self.assertIn("<p>Uno.</p>", out)
        self.assertIn("<p>Dos.</p>", out)
        self.assertNotIn('<p class="transcripcion">', out)
        self.assertEqual(out.count("<div"), 1)
        self.assertEqual(out.count("</div>"), 1)

    def test_pagebreak_between_paragraphs_stays_inside_div(self):
        frags = [_frag("Uno. [p. 44]"), _pagebreak(45), _frag("Dos. [p. 45]")]
        out = "".join(_group_transcription_paragraphs(frags))
        div = out[out.index('<div class="transcripcion">'):]
        self.assertIn("pagebreak", div)
        self.assertIn("<p>Uno. [p. 44]</p>", div)
        self.assertIn("<p>Dos. [p. 45]</p>", div)

    def test_body_paragraph_breaks_the_run(self):
        frags = [_frag("Uno."), "<p>Prosa.</p>\n", _frag("Dos.")]
        out = _group_transcription_paragraphs(frags)
        self.assertEqual(out, frags)


class TestTranscriptionContinuation(unittest.TestCase):
    def test_closed_quote_does_not_swallow_following_prose(self):
        # La cita cierra con referencia de página; el párrafo siguiente es
        # prosa del cuerpo aunque su primera línea conserve la sangría.
        quote = _block(["…Día del Juicio. [p. 22]"], [87.0], 11.0)
        prose = _block(["Antonia asume una actuación.", "Resto del párrafo."], [87.0, 68.0], 12.0)
        blocks, _kinds = _merge_transcription_continuations(
            [quote, prose], ["paragraph", "paragraph"], 12.0
        )
        self.assertEqual(len(blocks), 2)

    def test_open_quote_still_merges_indented_continuation(self):
        quote = _block(["La cita queda sin cerrar"], [87.0], 11.0)
        cont = _block(["y sigue en el bloque siguiente."], [87.0, 68.0], 12.0)
        blocks, _kinds = _merge_transcription_continuations(
            [quote, cont], ["paragraph", "paragraph"], 12.0
        )
        self.assertEqual(len(blocks), 1)
        self.assertTrue(blocks[0].get("_transcription"))


if __name__ == "__main__":
    unittest.main()
