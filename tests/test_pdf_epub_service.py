"""Pruebas del flujo directo PDF → EPUB 3 accesible."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from pdf_epub_service import (
    PdfEpubError,
    PdfToEpubOptions,
    build_epub_from_pdf,
    build_epub_from_pdfs,
    inspect_legal_page,
    preflight_pdf,
)

ROOT = Path(__file__).resolve().parents[1]
XHTML_NS = "http://www.w3.org/1999/xhtml"

RECORDS = {
    "UNAM": {
        "expansion": "Universidad Nacional Autónoma de México",
        "status": "approved",
        "language": "es",
    },
    "IC": {
        "expansion": "intervalo de confianza",
        "status": "approved",
        "language": "es",
        "glossary": False,
    },
    "WHO": {
        "expansion": "World Health Organization",
        "status": "approved",
        "language": "en",
    },
}


def _chapter(filename: str, title: str, body: str, lang: str = "es") -> dict:
    html = (
        '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>%s</title></head><body><main><article><h1>%s</h1>%s"
        "</article></main></body></html>" % (lang, title, title, body)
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
            '<p>La UNAM publicó el informe en https://www.unam.mx y la UNAM '
            "lo confirmó. Además, <span lang=\"en\">the results are consistent "
            "with previous studies on the subject</span>.</p>",
        ),
        _chapter(
            "capitulo-dos.html",
            "Capítulo dos",
            "<p>La UNAM y el IC aparecen aquí; la OMS representa a la "
            "<span>WHO</span> en el texto.</p>",
        ),
    ]


def _fake_process(data, name, **kwargs):
    if data == b"roto":
        raise ValueError("PDF roto")
    return _chapters(), []


class TestPdfEpubService(unittest.TestCase):
    def test_direct_flow_builds_accessibility_artifacts(self):
        with patch("pdf_epub_service.load_entry_records", return_value=RECORDS):
            with patch("extractor.process_pdf", side_effect=_fake_process) as proc:
                options = PdfToEpubOptions(
                    language="es",
                    tag_acronyms=True,
                    acronym_glossary=True,
                    epubcheck=False,
                    metadata={
                        "title": "Obra de prueba",
                        "creators": ["Autora Ejemplo"],
                        "role": "autora",
                        "doi": "10.1234/ejemplo",
                    },
                )
                result = build_epub_from_pdf(b"%PDF-1.7", "obra.pdf", options)

        self.assertTrue(proc.called)
        self.assertFalse(proc.call_args.kwargs["tag_acronyms"])
        self.assertTrue(result.epub.startswith(b"PK"))
        self.assertTrue(result.folder_zip.startswith(b"PK"))
        self.assertEqual(result.documents, 3)  # dos capítulos + glosario
        self.assertEqual(result.metadata["title"], "Obra de prueba")
        self.assertEqual(result.metadata["creators"], ["Autora Ejemplo"])
        self.assertEqual(result.metadata["doi"], "10.1234/ejemplo")

        report = result.report
        self.assertNotEqual(report["status"], "errors")
        self.assertEqual(report["validation"]["errors"], 0)
        self.assertEqual(report["languages"]["primary"], "es")
        self.assertGreaterEqual(report["languages"]["tagged_parts"].get("en", 0), 1)
        self.assertEqual(report["acronyms"]["total"], 3)
        self.assertTrue(report["acronyms"]["glossary_generated"])
        self.assertEqual(report["acronyms"]["glossary_entries"], 2)
        self.assertIsInstance(report["acronyms"]["unapproved_candidates"], list)

        # ONIX Issue 70: se emiten solo códigos con evidencia; sin conformidad
        # manual no aparecen 04/82/85.
        onix_codes = report["onix"]["feature_codes"]
        self.assertIn("11", onix_codes)
        self.assertIn("22", onix_codes)
        for code in ("04", "82", "85"):
            self.assertNotIn(code, onix_codes)
        self.assertTrue(result.onix_xml.startswith("<?xml"))
        self.assertIn("ProductFormFeatureType>09<", result.onix_xml)
        self.assertIn("ProductFormFeatureValue>11<", result.onix_xml)

        with zipfile.ZipFile(io.BytesIO(result.epub)) as zf:
            names = set(zf.namelist())
            self.assertIn("OEBPS/glosario.xhtml", names)
            glossary = zf.read("OEBPS/glosario.xhtml").decode("utf-8")
            self.assertIn('epub:type="glossary"', glossary)
            self.assertIn('role="doc-glossary"', glossary)
            self.assertIn(">UNAM</abbr>", glossary)
            self.assertIn(">WHO</abbr>", glossary)
            self.assertNotIn(">IC</abbr>", glossary)  # glossary: false
            self.assertIn(
                '<dd lang="en" xml:lang="en">World Health Organization</dd>',
                glossary,
            )
            toc = zf.read("OEBPS/toc.xhtml").decode("utf-8")
            self.assertIn("glosario.xhtml", toc)
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn("Obra de prueba", opf)
            cap1 = zf.read("OEBPS/capitulo-uno.xhtml").decode("utf-8")
            cap2 = zf.read("OEBPS/capitulo-dos.xhtml").decode("utf-8")
            self.assertIn('<abbr title="Universidad Nacional Autónoma de México"', cap1)
            self.assertEqual(cap1.count("<abbr"), 1)
            self.assertIn('lang="en"', cap1)
            self.assertIn('xml:lang="en"', cap1)
            # Primera aparición en el libro: UNAM ya no se repite en el cap. 2.
            self.assertNotIn(">UNAM</abbr>", cap2)
            self.assertIn(">IC</abbr>", cap2)
            self.assertTrue(">WHO</abbr>" in cap2 or ">WHO</abbr>" in cap1)

    def test_acronyms_can_be_disabled(self):
        with patch("extractor.process_pdf", side_effect=_fake_process):
            result = build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(tag_acronyms=False, epubcheck=False),
            )
        self.assertFalse(result.report["acronyms"]["enabled"])
        self.assertEqual(result.report["acronyms"]["total"], 0)
        self.assertFalse(result.report["acronyms"]["glossary_generated"])
        with zipfile.ZipFile(io.BytesIO(result.epub)) as zf:
            self.assertNotIn("OEBPS/glosario.xhtml", zf.namelist())
            self.assertNotIn(
                "<abbr", zf.read("OEBPS/capitulo-uno.xhtml").decode("utf-8")
            )

    def test_preflight_invalid_pdf_is_clear_error(self):
        with self.assertRaises(PdfEpubError):
            preflight_pdf(b"no es un PDF", "roto.pdf")

    @unittest.skipUnless((ROOT / "cc448.pdf").is_file(), "Se necesita cc448.pdf")
    def test_preflight_real_sample(self):
        info = preflight_pdf((ROOT / "cc448.pdf").read_bytes(), "cc448.pdf")
        self.assertGreater(info["pages"], 0)
        self.assertTrue(info["strategy"])
        self.assertEqual(info["language"], "es")
        self.assertGreater(info["approved_total"], 0)
        names = {row["acronym"] for row in info["approved_acronyms"]}
        self.assertIn("UNAM", names)
        self.assertEqual(info["legal_page"], 6)
        self.assertEqual(info["legal_page_source"], "default_page_6")
        self.assertEqual(info["title_source"], "legal_page")
        self.assertEqual(info["metadata"]["title"], "Café de Nayarit")
        self.assertEqual(info["metadata"]["role"], "coordinadores")
        self.assertEqual(info["metadata"]["doi"], "10.52501/cc.448")
        self.assertEqual(info["metadata"]["isbn"], "978-968-9774-03-7")
        self.assertFalse(
            any(
                "título" in w.lower() and "nombre del archivo" in w.lower()
                for w in info["warnings"]
            )
        )

    @unittest.skipUnless((ROOT / "cc448.pdf").is_file(), "Se necesita cc448.pdf")
    def test_inspect_legal_page_real_sample(self):
        data = (ROOT / "cc448.pdf").read_bytes()
        result = inspect_legal_page(data, "cc448.pdf", 6)
        self.assertEqual(result["legal_page"], 6)
        self.assertEqual(result["legal_page_source"], "manual")
        self.assertEqual(result["legal_metadata"]["title"], "Café de Nayarit")
        self.assertEqual(result["warnings"], [])
        with self.assertRaises(PdfEpubError):
            inspect_legal_page(data, "cc448.pdf", 9999)

    def test_legal_page_option_is_passed_and_empty_title_uses_legales(self):
        legales_html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>Legales</title></head><body><main>"
            '<section class="legales" aria-labelledby="legales-title">'
            '<h1 id="legales-title">Créditos y datos de la obra</h1>'
            "<p>La titularidad de los derechos patrimoniales y morales de esta "
            "obra pertenece a los coordinadores. Su uso se rige por una licencia "
            "Creative Commons BY-NC-ND 4.0 Internacional.</p>"
            "<p>ISBN: 978-968-9774-03-7</p><p>DOI: 10.52501/cc.999</p>"
            "<p>Título desde legales : subtítulo de prueba / coordinadores Ana "
            "Pérez y Luis Gómez. — Ciudad de México : Comunicación Científica, "
            "2026. (Colección Ciencia e Investigación).</p>"
            "</section></main></body></html>"
        )
        chapters = [
            _chapter("capitulo-uno.html", "Capítulo uno", "<p>Texto de prueba.</p>"),
            {
                "filename": "legales.html",
                "title": "Legales",
                "doi": None,
                "start": 5,
                "end": 5,
                "html": legales_html,
                "headings": [],
                "legal_page": 8,
                "legal_page_source": "manual",
            },
        ]
        with patch("extractor.process_pdf", return_value=(chapters, [])) as proc:
            result = build_epub_from_pdf(
                b"%PDF",
                "cc999.pdf",
                PdfToEpubOptions(
                    epubcheck=False,
                    legal_page=8,
                    metadata={"title": ""},
                ),
            )
        self.assertEqual(proc.call_args.kwargs["legal_page"], 8)
        self.assertEqual(result.metadata["title"], "Título desde legales")
        self.assertEqual(result.metadata["subtitle"], "subtítulo de prueba")
        self.assertEqual(result.metadata["creators"], ["Ana Pérez", "Luis Gómez"])
        self.assertEqual(result.metadata["isbn"], "978-968-9774-03-7")
        self.assertEqual(
            result.report["legal_page"],
            {"number": 8, "source": "manual", "profile": None},
        )

    def test_batch_applies_legal_pages_per_file(self):
        seen = []

        def fake(data, name, **kwargs):
            seen.append((name, kwargs.get("legal_page")))
            return _chapters(), []

        with patch("extractor.process_pdf", side_effect=fake):
            results = build_epub_from_pdfs(
                [("uno.pdf", b"%PDF"), ("dos.pdf", b"%PDF")],
                PdfToEpubOptions(epubcheck=False),
                legal_pages={"uno.pdf": 5, "dos.pdf": 9},
            )
        self.assertTrue(all(row["ok"] for row in results))
        self.assertEqual(seen, [("uno.pdf", 5), ("dos.pdf", 9)])

    def test_publisher_profile_supplies_default_legal_page(self):
        class FakeDoc:
            page_count = 10
            needs_pass = False
            metadata = {}

            def __getitem__(self, index):
                return self

            def get_text(self, *args, **kwargs):
                return "texto"

            def close(self):
                pass

        with patch("extractor.process_pdf", side_effect=_fake_process) as proc:
            result = build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(
                    epubcheck=False,
                    publisher_profile="comunicacion_cientifica",
                ),
            )
        self.assertEqual(proc.call_args.kwargs["legal_page_profile_page"], 6)
        self.assertEqual(result.report["legal_page"]["profile"], "comunicacion_cientifica")

    def test_math_inventory_path_is_forwarded_to_extractor(self):
        with patch("extractor.process_pdf", side_effect=_fake_process) as proc:
            build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(
                    epubcheck=False,
                    math_inventory_path="math/cc440/formulas.json",
                ),
            )
        self.assertEqual(
            proc.call_args.kwargs.get("math_inventory_path"),
            "math/cc440/formulas.json",
        )

    def test_use_approved_math_can_be_disabled(self):
        with patch("extractor.process_pdf", side_effect=_fake_process) as proc:
            build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(epubcheck=False, use_approved_math=False),
            )
        self.assertIs(proc.call_args.kwargs.get("math_inventory_path"), False)

    def test_require_math_complete_blocks_pending_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            inventory = Path(tmp) / "formulas.json"
            inventory.write_text(
                '{"book":"obra","formulas":['
                '{"id":"obra-p001-f01","page":1,"kind":"display",'
                '"status":"pending","latex":"","mathml":"","alt":""}]}',
                encoding="utf-8",
            )
            with patch("extractor.process_pdf", side_effect=_fake_process) as proc:
                with self.assertRaises(PdfEpubError):
                    build_epub_from_pdf(
                        b"%PDF",
                        "obra.pdf",
                        PdfToEpubOptions(
                            epubcheck=False,
                            math_inventory_path=str(inventory),
                            require_math_complete=True,
                        ),
                    )
            self.assertFalse(proc.called)

    @unittest.skipUnless(
        (ROOT / "math" / "cc440" / "formulas.json").is_file()
        and (
            (ROOT / "ccpdfs" / "cc440.pdf").is_file()
            or (ROOT / "cc440.pdf").is_file()
        ),
        "Se necesita math/cc440/formulas.json y cc440.pdf",
    )
    def test_math_inventory_preflight_reports_approved_and_pending(self):
        from pdf_epub_service import preflight_pdf

        pdf_path = (
            ROOT / "ccpdfs" / "cc440.pdf"
            if (ROOT / "ccpdfs" / "cc440.pdf").is_file()
            else ROOT / "cc440.pdf"
        )
        info = preflight_pdf(pdf_path.read_bytes(), "cc440.pdf")
        math_info = info.get("math_inventory")
        self.assertIsNotNone(math_info)
        self.assertGreaterEqual(math_info["approved"], 24)
        self.assertGreater(math_info["pending"], 0)

    def test_batch_isolates_errors(self):
        with patch("extractor.process_pdf", side_effect=_fake_process):
            results = build_epub_from_pdfs(
                [("bueno.pdf", b"%PDF"), ("roto.pdf", b"roto")],
                PdfToEpubOptions(epubcheck=False),
            )
        self.assertEqual(len(results), 2)
        self.assertTrue(results[0]["ok"])
        self.assertTrue(results[0]["result"]["epub"].startswith(b"PK"))
        self.assertFalse(results[1]["ok"])
        self.assertIn("PDF roto", results[1]["error"])

    def test_save_disk_and_keep_html_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            options = PdfToEpubOptions(
                epubcheck=False,
                save_disk=True,
                out_dir=tmp_path / "obra_epub",
                epub_path=tmp_path / "obra.epub",
                keep_html_dir=True,
                metadata={"title": "Obra guardada", "creators": ["Autor"]},
            )
            with patch("extractor.process_pdf", side_effect=_fake_process):
                result = build_epub_from_pdf(b"%PDF", "obra.pdf", options)
            self.assertTrue(result.saved)
            self.assertTrue((tmp_path / "obra.epub").is_file())
            self.assertTrue(
                (tmp_path / "obra_epub" / "OEBPS" / "content.opf").is_file()
            )
            self.assertTrue((tmp_path / "obra_html" / "capitulo-uno.html").is_file())
            self.assertTrue((tmp_path / "obra_html" / "orden.json").is_file())
            self.assertEqual(result.report["html_dir"], str(tmp_path / "obra_html"))
            self.assertTrue((tmp_path / "obra_onix_accesibilidad.xml").is_file())
            self.assertTrue((tmp_path / "obra_onix_accesibilidad.json").is_file())
            self.assertEqual(
                result.report["onix"]["xml_path"],
                str(tmp_path / "obra_onix_accesibilidad.xml"),
            )

    def test_onix_conformance_requires_manual_flag(self):
        with patch("extractor.process_pdf", side_effect=_fake_process):
            result = build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(
                    epubcheck=False,
                    accessibility_conforms=True,
                ),
            )
        codes = result.report["onix"]["feature_codes"]
        for code in ("04", "82", "85"):
            self.assertIn(code, codes)
        self.assertEqual(result.metadata["conformance"], "EPUB Accessibility 1.1 - WCAG 2.2 Level AA")

    def test_onix_export_can_be_disabled(self):
        with patch("extractor.process_pdf", side_effect=_fake_process):
            result = build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(epubcheck=False, export_onix=False),
            )
        self.assertEqual(result.onix_xml, "")
        self.assertFalse(result.report["onix"]["exported"])
        self.assertIn("11", result.report["onix"]["feature_codes"])

    def test_onix_manual_fields_are_exported(self):
        manual = {
            "summary": "Resumen revisado por el editor.",
            "assessment_date": "20261215",
            "reading_without_sight": True,
            "certification_name": "Certificadora Ejemplo",
            "certification_url": "https://example.org/cert",
            "certifier_credentialled_by_name": "Organismo Ejemplo",
        }
        with patch("extractor.process_pdf", side_effect=_fake_process):
            result = build_epub_from_pdf(
                b"%PDF",
                "obra.pdf",
                PdfToEpubOptions(epubcheck=False, onix_manual=manual),
            )
        codes = result.report["onix"]["feature_codes"]
        for code in ("00", "52", "88", "90", "91", "93"):
            self.assertIn(code, codes)
        self.assertIn("Resumen revisado por el editor.", result.onix_xml)
        self.assertIn("20261215", result.onix_xml)
        self.assertEqual(result.report["onix"]["warnings"], [])


if __name__ == "__main__":
    unittest.main()
