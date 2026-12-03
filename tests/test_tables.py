"""Pruebas de recuperación de encabezados de tabla fuera del recuadro."""

from __future__ import annotations

import unittest

from normalizer import _external_table_header


def _span(text, x0, y0, font="MinionPro-Semibold"):
    return {
        "text": text,
        "font": font,
        "size": 10.0,
        "bbox": (x0, y0, x0 + 20, y0 + 10),
    }


class TestExternalTableHeader(unittest.TestCase):
    def test_recovers_header_above_table(self):
        spans = [_span("Variable", 5, 20), _span("Resultados", 55, 20)]
        header = _external_table_header(spans, (0, 40, 100, 80), [0, 50, 100])
        self.assertEqual(header, ["Variable", "Resultados"])

    def test_requires_bold_header(self):
        spans = [
            _span("Variable", 5, 20, "MinionPro-Regular"),
            _span("Resultados", 55, 20, "MinionPro-Regular"),
        ]
        self.assertIsNone(
            _external_table_header(spans, (0, 40, 100, 80), [0, 50, 100])
        )

    def test_stacked_labels_get_a_space(self):
        spans = [
            _span("NCP", 5, 18),
            _span("Categoría", 5, 30),
            _span("Contribución", 55, 20),
        ]
        header = _external_table_header(spans, (0, 40, 100, 80), [0, 50, 100])
        self.assertEqual(header[0], "NCP Categoría")

    def test_not_enough_columns(self):
        spans = [_span("Única", 5, 20)]
        self.assertIsNone(_external_table_header(spans, (0, 40, 100, 80), [0, 50]))


if __name__ == "__main__":
    unittest.main()
