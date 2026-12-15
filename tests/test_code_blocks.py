"""Pruebas de detección y renderizado accesible de bloques de código."""

from __future__ import annotations

import unittest
from pathlib import Path

from code_blocks import (
    detect_code_blocks,
    render_code_html,
    split_code_blocks,
)
from epub_builder import convert_html_to_xhtml
from epub_spec_validate import validate_epub_spec  # noqa: F401
from a11y_validate import validate_accessibility  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def _row_block(number: int, y: float, spans: list[tuple[str, str, float, float]]) -> dict:
    """Construye un bloque PyMuPDF mínimo con una línea numerada."""
    line_spans = [
        {
            "text": str(number),
            "font": "CMR6",
            "bbox": (70.5, y + 0.5, 77.8, y + 6.4),
        }
    ]
    for text, font, x0, x1 in spans:
        line_spans.append(
            {
                "text": text,
                "font": font,
                "bbox": (x0, y, x1, y + 8.0),
            }
        )
    return {
        "type": 0,
        "bbox": (70.5, y, max(s["bbox"][2] for s in line_spans), y + 8.0),
        "lines": [
            {
                "bbox": (70.5, y, max(s["bbox"][2] for s in line_spans), y + 8.0),
                "spans": line_spans,
            }
        ],
    }


class TestCodeBlocks(unittest.TestCase):
    def _vhdl_page_blocks(self):
        return [
            _row_block(41, 65.0, [("SPI_CS", "CMTT8", 119.0, 148.0),
                                  (":", "CMTT8", 164.4, 168.7),
                                  ("out", "CMTT8", 174.8, 188.8)]),
            _row_block(42, 74.5, [("signal", "CMTT8", 103.8, 139.2),
                                  (" RST : std_logic;", "CMTT8", 139.2, 254.9)]),
            _row_block(43, 84.0, [("-- comentario", "CMSLTT10", 103.8, 180.0)]),
            _row_block(44, 93.5, [("begin", "CMTT8", 88.5, 112.0)]),
            # Bloque separado por un párrafo normal.
            {
                "type": 0,
                "bbox": (70.9, 140.0, 464.8, 165.0),
                "lines": [
                    {
                        "bbox": (70.9, 140.0, 464.8, 152.0),
                        "spans": [
                            {
                                "text": "Esta es una explicación en prosa normal del capítulo.",
                                "font": "CMR10",
                                "bbox": (70.9, 140.0, 464.8, 152.0),
                            }
                        ],
                    }
                ],
            },
            _row_block(45, 180.0, [("end", "CMTT8", 103.8, 124.1),
                                   ("component;", "CMTT8", 124.1, 173.7)]),
            _row_block(46, 189.5, [("architecture", "CMTT8", 103.8, 180.0)]),
        ]

    def test_detects_grouped_vhdl_without_line_numbers(self):
        regions = detect_code_blocks(self._vhdl_page_blocks())
        # El párrafo normal corta el primer bloque; el segundo queda aparte.
        self.assertEqual(len(regions), 2)
        first = regions[0]
        self.assertEqual(first["language"], "vhdl")
        self.assertEqual(first["line_start"], 41)
        self.assertEqual(first["line_end"], 44)
        self.assertIn("SPI_CS", first["text"])
        self.assertIn("out", first["text"])
        self.assertIn("signal RST : std_logic;", first["text"])
        self.assertIn("-- comentario", first["text"])
        self.assertIn("begin", first["text"])
        self.assertNotIn("41", first["text"].split())
        self.assertNotIn("42", first["text"].split())
        second = regions[1]
        self.assertEqual(second["line_start"], 45)
        self.assertEqual(second["line_end"], 46)
        self.assertIn("end", second["text"])
        self.assertIn("component;", second["text"])

    def test_split_removes_code_lines_and_keeps_prose(self):
        blocks = self._vhdl_page_blocks()
        regions, remaining = split_code_blocks(blocks)
        self.assertEqual(len(regions), 2)
        self.assertEqual(len(remaining), 1)
        self.assertIn("explicación en prosa", remaining[0]["lines"][0]["spans"][0]["text"])

    def test_render_pre_code_escapes_html_and_language_class(self):
        html = render_code_html(
            'if (a < b && c > 0) {\n  return "<ok>";\n}',
            language="c",
            block_id="codigo-1",
        )
        self.assertIn('<pre id="codigo-1"><code class="language-c">', html)
        self.assertIn("if (a &lt; b &amp;&amp; c &gt; 0)", html)
        self.assertIn("return \"&lt;ok&gt;\";", html)
        self.assertNotIn("<ok>", html)
        self.assertIn("</code></pre>", html)

    def test_render_caption_figure_and_scroll_region(self):
        html = render_code_html(
            "entity foo is\nend entity;",
            language="vhdl",
            block_id="listado-1",
            caption="Listado 1. Entidad VHDL.",
        )
        self.assertIn('<figure class="codigo" id="listado-1">', html)
        self.assertIn('<figcaption id="listado-1-caption">', html)
        self.assertIn("<pre><code class=\"language-vhdl\">", html)
        self.assertNotIn('tabindex="0"', html)

        scroll = render_code_html(
            "x = 1",
            language="python",
            block_id="listado-2",
            caption="Listado 2. Línea larga.",
            scrollable=True,
        )
        self.assertIn('class="code-scroll"', scroll)
        self.assertIn('role="region"', scroll)
        self.assertIn('aria-labelledby="listado-2-caption"', scroll)
        self.assertIn('tabindex="0"', scroll)

    def test_code_survives_xhtml_conversion_and_preserves_escapes(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><article><h1>Código</h1>"
            + render_code_html(
                "library IEEE;\nuse IEEE.STD_LOGIC_1164.ALL;\n-- x < y && z > 0",
                language="vhdl",
                block_id="codigo-1",
            )
            + "</article></main></body></html>"
        )
        xhtml, issues = convert_html_to_xhtml(html, css_href="styles.css", lang="es")
        self.assertEqual([i.message for i in issues if i.level == "error"], [])
        self.assertIn('<pre id="codigo-1">', xhtml)
        self.assertIn('<code class="language-vhdl">', xhtml)
        self.assertIn("x &lt; y &amp;&amp; z &gt; 0", xhtml)

    @unittest.skipUnless(
        (ROOT / "ccpdfs" / "339-PDF-Arquitectura-digital.pdf").is_file(),
        "Se necesita ccpdfs/339-PDF-Arquitectura-digital.pdf",
    )
    def test_detect_real_vhdl_page(self):
        import pymupdf

        doc = pymupdf.open(
            ROOT / "ccpdfs" / "339-PDF-Arquitectura-digital.pdf"
        )
        try:
            data = doc[327].get_text("dict")  # página 328
        finally:
            doc.close()
        regions = detect_code_blocks(data["blocks"])
        self.assertGreaterEqual(len(regions), 1)
        region = regions[0]
        self.assertEqual(region["language"], "vhdl")
        self.assertIn("SPI_CS", region["text"])
        self.assertIn("signal RST : std_logic", region["text"])
        self.assertIn("begin", region["text"])
        self.assertGreater(len(region["lines"]), 20)


if __name__ == "__main__":
    unittest.main()
