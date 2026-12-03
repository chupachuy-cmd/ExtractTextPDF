"""Pruebas de captura de portada como image/cover.jpg."""

from __future__ import annotations

import io
import unittest

import pymupdf
from PIL import Image

from normalizer import cover_image


class TestCoverImage(unittest.TestCase):
    def _pdf(self, pages):
        doc = pymupdf.open()
        for fill in pages:
            page = doc.new_page(width=300, height=400)
            if fill is not None:
                page.draw_rect(
                    pymupdf.Rect(20, 20, 280, 380),
                    color=(0, 0, 0),
                    fill=fill,
                    width=2,
                )
        return doc

    def test_first_page_is_cover_jpeg(self):
        doc = self._pdf([(0.2, 0.4, 0.6)])
        try:
            images = []
            name = cover_image(doc, images)
        finally:
            doc.close()
        self.assertEqual(name, "cover.jpg")
        self.assertEqual(images[0][0], "cover.jpg")
        data = images[0][1]
        self.assertTrue(data.startswith(b"\xff\xd8"))
        im = Image.open(io.BytesIO(data))
        self.assertEqual(im.format, "JPEG")
        self.assertEqual(im.width, 1500)
        self.assertGreater(im.height, 0)

    def test_blank_first_page_falls_back_to_second(self):
        doc = self._pdf([None, (0.8, 0.2, 0.1)])
        try:
            images = []
            name = cover_image(doc, images)
        finally:
            doc.close()
        self.assertEqual(name, "cover.jpg")
        self.assertTrue(images[0][1].startswith(b"\xff\xd8"))

    def test_all_blank_pages_have_no_cover(self):
        doc = self._pdf([None, None])
        try:
            images = []
            name = cover_image(doc, images)
        finally:
            doc.close()
        self.assertIsNone(name)
        self.assertEqual(images, [])


if __name__ == "__main__":
    unittest.main()
