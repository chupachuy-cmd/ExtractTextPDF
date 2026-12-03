"""Pruebas de marcas de página (doc-pagebreak).

Regla: una marca de página señala el punto exacto donde empieza la página
siguiente. Si un bloque se difiere y absorbe varias páginas, las marcas se
guardan dentro del bloque (en la línea donde cambia la página) y no se
acumulan delante de él ni dentro de la primera entrada de una bibliografía.
"""

from __future__ import annotations

import unittest

from normalizer import (
    _move_pagebreaks_before_headings,
    _pagebreak_span,
    _render_block,
    _render_paragraph,
    _render_references,
    _wrap_bibliography,
)


def _line(text):
    return {
        "bbox": (0.0, 0.0, 300.0, 10.0),
        "spans": [{
            "text": text,
            "size": 10.0,
            "font": "MinionPro-Regular",
            "bbox": (0.0, 0.0, 300.0, 10.0),
        }],
    }


def _block(lines, breaks=()):
    return {
        "lines": [_line(t) for t in lines],
        "bbox": (0.0, 0.0, 300.0, 10.0 * len(lines)),
        "_page_breaks": list(breaks),
    }


class TestPagebreakSpan(unittest.TestCase):
    def test_span_has_name_role_and_id(self):
        span = _pagebreak_span(36, "cap1")
        self.assertIn('data-epub-type="pagebreak"', span)
        self.assertIn('role="doc-pagebreak"', span)
        self.assertIn('aria-label="Página 36"', span)
        self.assertIn('id="pag-cap1-36"', span)


class TestParagraphPagebreaks(unittest.TestCase):
    def test_break_inserted_at_line_boundary_inside_paragraph(self):
        block = _block(
            ["Acemoglu, D. (2020). Robots and jobs.", "Adiguzel, T. (2023). Education."],
            breaks=[(1, _pagebreak_span(36, "cap1"))],
        )
        html = _render_paragraph(block, {})
        self.assertTrue(html.startswith("<p>"))
        self.assertTrue(html.rstrip().endswith("</p>"))
        self.assertIn("Página 36", html)
        # La marca queda entre las dos líneas, no antes del párrafo.
        self.assertLess(html.index("Robots"), html.index("Página 36"))
        self.assertLess(html.index("Página 36"), html.index("Education"))

    def test_block_without_breaks_is_unchanged(self):
        block = _block(["Una línea.", "Otra línea."])
        self.assertEqual(_render_paragraph(block, {}), "<p>Una línea. Otra línea.</p>\n")

    def test_list_pagebreak_goes_inside_the_next_item_once(self):
        block = _block(["• Uno", "• Dos"], breaks=[(1, _pagebreak_span(44, "cap2"))])
        html = _render_block(block, "paragraph", {}, 12.0, "cap2", None)[0]
        self.assertEqual(html.count('id="pag-cap2-44"'), 1)
        self.assertGreater(html.index("pag-cap2-44"), html.index("<li>"))


class TestPagebreakOrder(unittest.TestCase):
    def test_break_after_h2_moves_before_heading(self):
        heading = '<h2 id="cap1-1">Resumen</h2>\n'
        brk = _pagebreak_span(28, "cap1")
        out = _move_pagebreaks_before_headings([heading, brk, "<p>Texto.</p>\n"])
        self.assertEqual(out[0], brk)
        self.assertEqual(out[1], heading)
        self.assertEqual(out[2], "<p>Texto.</p>\n")

    def test_break_after_h3_moves_before_heading(self):
        heading = '<h3 id="cap1-1-1">Apartado</h3>\n'
        brk = _pagebreak_span(29, "cap1")
        out = _move_pagebreaks_before_headings([heading, brk])
        self.assertEqual(out, [brk, heading])

    def test_break_after_h4_moves_before_heading(self):
        heading = '<h4 id="cap1-1-1-1">Detalle</h4>\n'
        brk = _pagebreak_span(30, "cap1")
        out = _move_pagebreaks_before_headings([heading, brk])
        self.assertEqual(out, [brk, heading])

    def test_break_after_h1_moves_before_heading(self):
        heading = '<h1 id="cap1">Capítulo</h1>\n'
        brk = _pagebreak_span(27, "cap1")
        out = _move_pagebreaks_before_headings([heading, brk])
        self.assertEqual(out, [brk, heading])

    def test_break_not_after_heading_is_unchanged(self):
        brk = _pagebreak_span(30, "cap1")
        frags = ["<p>Texto.</p>\n", brk, "<p>Más.</p>\n"]
        self.assertEqual(_move_pagebreaks_before_headings(frags), frags)

    def test_two_breaks_after_heading_keep_order(self):
        heading = '<h2>Resumen</h2>\n'
        brk1 = _pagebreak_span(31, "cap1")
        brk2 = _pagebreak_span(32, "cap1")
        out = _move_pagebreaks_before_headings([heading, brk1, brk2])
        self.assertEqual(out, [brk1, brk2, heading])


class TestBibliographyPagebreaks(unittest.TestCase):
    def test_breaks_are_distributed_between_entries(self):
        block = _block(
            [
                "Acemoglu, D. (2020). Robots and jobs.",
                "Adiguzel, T. (2023). Education with AI.",
                "Alawi, F. (2023). Artificial intelligence.",
            ],
            breaks=[
                (1, _pagebreak_span(36, "cap1")),
                (2, _pagebreak_span(37, "cap1")),
            ],
        )
        refs = _render_references(block, {})
        self.assertEqual(len(refs), 3)
        joined = "".join(refs)
        self.assertEqual(joined.count("doc-pagebreak"), 2)
        # Una marca junto a la primera entrada y otra junto a la tercera; nunca
        # las dos apiladas antes de la primera.
        first = refs[0]
        self.assertLessEqual(first.count("doc-pagebreak"), 1)

    def test_wrap_bibliography_does_not_stack_all_breaks_in_first_item(self):
        heading = '<h2 id="refs">Referencias</h2>\n'
        pb36 = _pagebreak_span(36, "cap1")
        pb37 = _pagebreak_span(37, "cap1")
        frags = [
            heading,
            pb36,
            '<p class="referencia">A. (2020). Uno.</p>\n',
            pb37,
            '<p class="referencia">B. (2021). Dos.</p>\n',
        ]
        out = "".join(_wrap_bibliography(frags))
        lis = out.split("<li")[1:]
        self.assertEqual(len(lis), 2)
        self.assertEqual(lis[0].count("doc-pagebreak"), 1)
        self.assertEqual(lis[1].count("doc-pagebreak"), 1)
        self.assertEqual(out.count("doc-pagebreak"), 2)


if __name__ == "__main__":
    unittest.main()
