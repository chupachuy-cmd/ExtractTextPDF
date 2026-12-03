"""Pruebas de la fachada PDF → HTML sin Streamlit."""

from __future__ import annotations

import unittest

from pdf_service import process_files


class TestPdfService(unittest.TestCase):
    def test_invalid_pdf_is_reported_per_file(self):
        result = process_files(
            [("roto.pdf", b"no es un PDF")],
            only_with_doi=True,
            css_href="",
            strategy="auto",
        )
        self.assertEqual(len(result), 1)
        name, chapters, images, error = result[0]
        self.assertEqual(name, "roto.pdf")
        self.assertIsNone(chapters)
        self.assertIsNone(images)
        self.assertIsNotNone(error)


if __name__ == "__main__":
    unittest.main()
