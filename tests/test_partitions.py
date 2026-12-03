"""Pruebas de la partición DOI: capítulo, materia o sección."""

from __future__ import annotations

import unittest

from extractor import _entry_partition, doi_kind


class TestDoiKind(unittest.TestCase):
    def test_matter_doi_has_zero_chapter(self):
        self.assertEqual(doi_kind("10.52501/cc.399.00.02"), "matter")
        self.assertEqual(doi_kind("10.52501/cc.455.00.04"), "matter")

    def test_chapter_doi(self):
        self.assertEqual(doi_kind("10.52501/cc.399.01"), "chapter")
        self.assertEqual(doi_kind("10.52501/cc207.01"), "chapter")

    def test_chapter_subsection_doi_is_not_matter(self):
        self.assertEqual(doi_kind("10.52501/cc.401.08.01"), "chapter")
        self.assertEqual(doi_kind("10.52501/cc.444.09.01"), "chapter")

    def test_book_doi(self):
        self.assertEqual(doi_kind("10.52501/cc.399"), "book")


class TestEntryPartition(unittest.TestCase):
    def _entry(self, title, doi=None, level=1, start=20):
        return {"title": title, "doi": doi, "level": level, "start": start}

    def test_introduction_with_matter_doi_is_front(self):
        entry = self._entry("Introducción", "10.52501/cc.399.00.02")
        self.assertEqual(_entry_partition(entry, 30, 100), "front")

    def test_introduction_with_chapter_doi_is_body(self):
        entry = self._entry("Introducción", "10.52501/cc.399.01")
        self.assertEqual(_entry_partition(entry, 30, 100), "body")

    def test_conclusions_with_matter_doi_is_back(self):
        entry = self._entry("Conclusiones", "10.52501/cc.455.00.04")
        self.assertEqual(_entry_partition(entry, 30, 100), "back")

    def test_conclusions_with_chapter_doi_is_body(self):
        entry = self._entry("Conclusiones", "10.52501/cc.444.09.01")
        self.assertEqual(_entry_partition(entry, 30, 100), "body")

    def test_conclusions_without_doi_after_chapters_is_back(self):
        entry = self._entry("Conclusiones", None, start=110)
        self.assertEqual(_entry_partition(entry, 30, 100), "back")

    def test_introduction_without_doi_before_first_chapter_is_front(self):
        entry = self._entry("Introducción", None, start=10)
        self.assertEqual(_entry_partition(entry, 30, 100), "front")

    def test_level_two_matter_is_section(self):
        entry = self._entry("1. Introduction", None, level=2, start=31)
        self.assertEqual(_entry_partition(entry, 30, 100), "section")


if __name__ == "__main__":
    unittest.main()
