"""Validación EPUB de extremo a extremo con el dominio curado activo (Fase 3-4)."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import ace_validate
import acronyms
import epub_validate
from pdf_epub_service import PdfToEpubOptions, build_epub_from_pdf

ROOT = Path(__file__).resolve().parent.parent


def _chapter(filename: str, title: str, body: str) -> dict:
    html = (
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>%s</title></head><body><main><article><h1>%s</h1>%s"
        "</article></main></body></html>" % (title, title, body)
    )
    return {
        "filename": filename,
        "title": title,
        "doi": None,
        "start": 0,
        "end": 0,
        "html": html,
        "headings": [],
    }


def _chapters() -> list[dict]:
    return [
        _chapter(
            "capitulo-uno.html",
            "Capítulo uno",
            "<p>Usamos TLS y HTTP con una API segura. También MAC, RADIUS, AES y "
            "HMAC en el protocolo.</p><p>El estándar SSL y el formato PDF aparecen "
            "en la documentación.</p>",
        ),
        _chapter(
            "capitulo-dos.html",
            "Capítulo dos",
            "<p>La VPN y SSH protegen la conexión; el DNS resuelve nombres y DHCP "
            "asigna direcciones.</p>",
        ),
    ]


def _fake_process(data, name, **kwargs):
    return _chapters(), []


def _build() -> object:
    records = acronyms.load_entry_records(ROOT / "acronyms" / "global.json")
    with patch("pdf_epub_service.load_entry_records", return_value=records), patch(
        "extractor.process_pdf", side_effect=_fake_process
    ):
        return build_epub_from_pdf(
            b"%PDF-1.7",
            "validacion_dominio.pdf",
            PdfToEpubOptions(
                language="es",
                tag_acronyms=True,
                acronym_glossary=True,
                epubcheck=False,
                metadata={
                    "title": "Validación dominio",
                    "creators": ["Prueba"],
                    "language": "es",
                },
            ),
        )


class TestDomainEpub(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.domain_path = ROOT / "acronyms" / "domains" / "nist-csrc.json"
        if not cls.domain_path.is_file():
            raise unittest.SkipTest("Aún no se generó el dominio curado")
        cls.result = _build()

    def test_excerpt_validation_and_glossary_with_definitions(self):
        result = self.result
        self.assertNotEqual(result.report["status"], "errors")
        self.assertEqual(result.report["validation"]["errors"], 0)
        self.assertTrue(result.report["acronyms"]["glossary_generated"])
        with zipfile.ZipFile(io.BytesIO(result.epub)) as archive:
            names = set(archive.namelist())
            self.assertIn("OEBPS/glosario.xhtml", names)
            glossary = archive.read("OEBPS/glosario.xhtml").decode("utf-8")
            chapter_one = archive.read("OEBPS/capitulo-uno.xhtml").decode("utf-8")
            toc = archive.read("OEBPS/toc.xhtml").decode("utf-8")
        self.assertIn('epub:type="glossary"', glossary)
        self.assertIn('role="doc-glossary"', glossary)
        self.assertIn('class="definicion"', glossary)
        self.assertIn('class="fuente"', glossary)
        self.assertIn("Fuente:", glossary)
        self.assertIn(">TLS</abbr>", glossary)
        self.assertIn(">API</abbr>", glossary)
        self.assertIn('<abbr title="Transport Layer Security"', chapter_one)
        # El nav del índice debe ser válido para EPUBCheck (sin ARIA no permitida).
        self.assertNotIn('aria-labelledby="toc-title"', toc)
        self.assertIn('role="doc-toc"', toc)

    @unittest.skipUnless(
        epub_validate.find_epubcheck_jar() is not None
        and epub_validate.find_java_executable() is not None,
        "EPUBCheck/Java no disponibles",
    )
    def test_epubcheck_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "validacion.epub"
            path.write_bytes(self.result.epub)
            check = epub_validate.run_epubcheck(path, timeout=120)
        self.assertTrue(check.available)
        self.assertTrue(check.ok, check.output[-1200:])
        self.assertEqual(check.returncode, 0)

    @unittest.skipUnless(
        ace_validate.find_ace_executable() is not None,
        "Ace by DAISY no disponible",
    )
    def test_ace_without_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "validacion.epub"
            path.write_bytes(self.result.epub)
            result = ace_validate.run_ace(path, timeout=180)
        self.assertTrue(result.available)
        self.assertTrue(result.ok, result.output[-1200:])
        self.assertEqual(result.counts.get("critical", 0), 0)
        self.assertEqual(result.counts.get("serious", 0), 0)


if __name__ == "__main__":
    unittest.main()
