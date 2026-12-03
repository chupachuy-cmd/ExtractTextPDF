"""Pruebas del archivo de orden lectura (orden.json) y su uso en el spine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lxml import etree

from epub_builder import analyze_folder, build_opf
from extractor import build_order_json
from rules import ORDER_FILENAME

OPF_NS = "http://www.idpf.org/2007/opf"


def _html(title: str) -> str:
    return (
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>%s</title></head><body><main><section>"
        "<h1>%s</h1><p>Texto.</p>"
        "</section></main></body></html>" % (title, title)
    )


def _write_folder(root: Path, order=None, toc_order=None):
    (root / "styles.css").write_text("body{}", encoding="utf-8")
    for name in ("title.html", "a.html", "b.html", "c.html"):
        (root / name).write_text(_html(name), encoding="utf-8")
    toc_order = toc_order or ("a.html", "b.html", "c.html")
    links = "".join('<li><a href="%s">%s</a></li>' % (name, name) for name in toc_order)
    (root / "toc.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><title>Índice</title></head>'
        '<body><nav><ol>%s</ol></nav></body></html>' % links,
        encoding="utf-8",
    )
    if order is not None:
        (root / ORDER_FILENAME).write_text(
            json.dumps({"version": 1, "order": order}, ensure_ascii=False),
            encoding="utf-8",
        )


class TestOrderJson(unittest.TestCase):
    def test_build_order_includes_front_matter_and_body(self):
        books = [{"results": [
            {"filename": "title.html"},
            {"filename": "toc.html"},
            {"filename": "cc.461.01.html"},
            {"filename": "cc.461.02.html"},
        ]}]
        payload = json.loads(build_order_json(books))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(
            payload["order"],
            ["title.html", "cc.461.01.html", "cc.461.02.html"],
        )

    def test_build_order_deduplicates(self):
        books = [
            {"results": [{"filename": "a.html"}, {"filename": "b.html"}]},
            {"results": [{"filename": "a.html"}, {"filename": "c.html"}]},
        ]
        payload = json.loads(build_order_json(books))
        self.assertEqual(payload["order"], ["a.html", "b.html", "c.html"])


class TestOrderFileInEpub(unittest.TestCase):
    def test_order_file_controls_body_spine(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_folder(
                root,
                order=["title.html", "c.html", "a.html", "b.html"],
                toc_order=("a.html", "b.html", "c.html"),
            )
            book = analyze_folder(root)

        body = [d.href for d in book.documents if d.kind == "body"]
        self.assertEqual(body, ["c.xhtml", "a.xhtml", "b.xhtml"])

        root = etree.fromstring(build_opf(book).encode("utf-8"))
        manifest = root.find("{%s}manifest" % OPF_NS)
        href_by_id = {
            item.get("id"): item.get("href")
            for item in manifest.findall("{%s}item" % OPF_NS)
        }
        spine = root.find("{%s}spine" % OPF_NS)
        spine_hrefs = [
            href_by_id.get(el.get("idref"))
            for el in spine.findall("{%s}itemref" % OPF_NS)
        ]
        body_hrefs = [
            href for href in spine_hrefs
            if href in {"a.xhtml", "b.xhtml", "c.xhtml"}
        ]
        self.assertEqual(body_hrefs, ["c.xhtml", "a.xhtml", "b.xhtml"])
        self.assertLess(
            spine_hrefs.index("titlepage.xhtml"),
            spine_hrefs.index("toc.xhtml"),
        )

    def test_without_order_file_falls_back_to_toc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_folder(root, toc_order=("b.html", "a.html", "c.html"))
            book = analyze_folder(root)
        body = [d.href for d in book.documents if d.kind == "body"]
        self.assertEqual(body, ["b.xhtml", "a.xhtml", "c.xhtml"])

    def test_order_file_with_unknown_names_is_ignored_per_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_folder(root, order=["no-existe.html", "b.html", "a.html"])
            book = analyze_folder(root)
        body = [d.href for d in book.documents if d.kind == "body"]
        self.assertEqual(body[:2], ["b.xhtml", "a.xhtml"])


if __name__ == "__main__":
    unittest.main()
