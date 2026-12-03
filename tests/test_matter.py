"""Pruebas de selección de materia frontal/final sin DOI."""

from __future__ import annotations

import unittest

from extractor import _select_entries


class TestMatterSelection(unittest.TestCase):
    def test_level1_matter_without_doi_survives_chapter_doi_filter(self):
        entries = [
            {"title": "1. Capítulo", "doi": "10.1/cap1", "level": 1},
            {"title": "Prólogo", "doi": None, "level": 1},
            {"title": "Resumen", "doi": None, "level": 2},
            {"title": "Comité editorial IV", "doi": None, "level": 1},
            {"title": "Agradecimientos", "doi": None, "level": 1},
        ]
        selected = _select_entries(entries, True, True)
        titles = [e["title"] for e in selected]
        self.assertIn("Prólogo", titles)
        self.assertIn("Comité editorial IV", titles)
        self.assertIn("Agradecimientos", titles)
        self.assertNotIn("Resumen", titles)

    def test_synthetic_matter_entry_survives(self):
        entries = [
            {"title": "1. Capítulo", "doi": "10.1/cap1", "level": 1},
            {"title": "Agradecimientos", "doi": None, "level": 1, "_matter": True},
        ]
        selected = _select_entries(entries, True, True)
        self.assertEqual([e["title"] for e in selected], ["1. Capítulo", "Agradecimientos"])


if __name__ == "__main__":
    unittest.main()
