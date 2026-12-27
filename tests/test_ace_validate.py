"""Pruebas de la integración de Ace by DAISY en la auditoría."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ace_validate import (
    AceResult,
    ace_finding_code,
    ace_impact_to_severity,
    find_ace_executable,
    parse_ace_report,
    summarize_violations,
)
from epub_audit_report import audit_report_to_markdown
from epub_audit_service import audit_epub_bytes
from epub_builder import analyze_folder, build_book


def _sample_ace_report() -> dict:
    return {
        "@type": "earl:report",
        "earl:assertedBy": {
            "@type": "earl:software",
            "doap:release": {"doap:revision": "1.4.6"},
        },
        "assertions": [
            {
                "@type": "earl:assertion",
                "earl:testSubject": {"url": "OEBPS\\chap1.xhtml"},
                "assertions": [
                    {
                        "@type": "earl:assertion",
                        "earl:test": {
                            "earl:impact": "critical",
                            "dct:title": "image-alt",
                            "dct:description": "Ensure <img> elements have alternative text",
                            "help": {
                                "url": "http://kb.daisy.org/publishing/docs/html/images.html",
                                "dct:title": "Images",
                                "dct:description": "Images must have alternative text",
                            },
                        },
                        "earl:result": {
                            "earl:outcome": "fail",
                            "dct:description": "Element does not have an alt attribute",
                            "earl:pointer": {"css": ["img"], "cfi": ["/4/2/6"]},
                        },
                    },
                    {
                        "@type": "earl:assertion",
                        "earl:test": {
                            "earl:impact": "moderate",
                            "dct:title": "heading-order",
                            "dct:description": "Heading order invalid",
                        },
                        "earl:result": {
                            "earl:outcome": "fail",
                            "dct:description": "Heading order invalid",
                            "earl:pointer": {"css": ["h3"], "cfi": ["/4/2/4"]},
                        },
                    },
                    {
                        "@type": "earl:assertion",
                        "earl:test": {
                            "earl:impact": "serious",
                            "dct:title": "passed-rule",
                        },
                        "earl:result": {"earl:outcome": "pass"},
                    },
                ],
            }
        ],
    }


def _build_epub(root: Path) -> tuple[Path, Path]:
    source = root / "source"
    source.mkdir()
    (source / "index.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>Capítulo</title></head><body><main><article>"
        "<h1>Capítulo</h1><p>Texto de prueba.</p></article></main></body></html>",
        encoding="utf-8",
    )
    (source / "toc.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><title>Índice</title></head>'
        '<body><main><h1>Índice</h1><nav aria-label="Índice"><ol>'
        '<li><a href="index.html">Capítulo</a></li></ol></nav></main></body></html>',
        encoding="utf-8",
    )
    book = analyze_folder(source)
    folder, epub_path, _issues = build_book(
        book,
        root / "out_epub",
        root / "out.epub",
        overwrite=True,
    )
    return folder, epub_path


class TestAceReportParsing(unittest.TestCase):
    def test_parse_report_extracts_failed_assertions(self):
        violations = parse_ace_report(_sample_ace_report())
        self.assertEqual(len(violations), 2)
        first = violations[0]
        self.assertEqual(first["rule"], "image-alt")
        self.assertEqual(first["impact"], "critical")
        self.assertEqual(first["file"], "OEBPS/chap1.xhtml")
        self.assertEqual(first["selector"], "img")
        self.assertIn("alt attribute", first["description"])
        self.assertIn("kb.daisy.org", first["help_url"])
        self.assertIn("alternative text", first["help_description"])

        counts, rules = summarize_violations(violations)
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["critical"], 1)
        self.assertEqual(counts["moderate"], 1)
        self.assertEqual(rules[0]["rule"], "image-alt")
        self.assertEqual(rules[0]["impact"], "critical")

    def test_code_and_severity_mapping(self):
        self.assertEqual(ace_finding_code("image-alt"), "ACE_IMAGE_ALT")
        self.assertEqual(ace_finding_code("epub-type-has-matching-role"), "ACE_EPUB_TYPE_HAS_MATCHING_ROLE")
        self.assertEqual(ace_impact_to_severity("critical"), "error")
        self.assertEqual(ace_impact_to_severity("serious"), "error")
        self.assertEqual(ace_impact_to_severity("moderate"), "warning")
        self.assertEqual(ace_impact_to_severity("minor"), "info")
        self.assertEqual(ace_impact_to_severity("desconocido"), "warning")

    def test_resolve_ace_file_uses_epub_root(self):
        from types import SimpleNamespace

        from epub_audit_rules import _resolve_ace_file

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "OEBPS").mkdir()
            (root / "OEBPS" / "chap1.xhtml").write_text(
                "<html/>", encoding="utf-8"
            )
            loaded = SimpleNamespace(
                root=root, opf_rel="OEBPS/content.opf", source_name="x.epub"
            )
            self.assertEqual(
                _resolve_ace_file(loaded, "chap1.xhtml"), "OEBPS/chap1.xhtml"
            )
            self.assertEqual(
                _resolve_ace_file(loaded, "OEBPS\\content.opf"),
                "OEBPS/content.opf",
            )
            self.assertEqual(
                _resolve_ace_file(loaded, "inexistente.xhtml"),
                "inexistente.xhtml",
            )

    def test_find_ace_explicit_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "ace.cmd"
            fake.write_text("@echo off\n", encoding="utf-8")
            self.assertEqual(find_ace_executable(fake), fake)


class TestAceAuditIntegration(unittest.TestCase):
    def test_ace_violations_become_findings_and_report_section(self):
        violations = parse_ace_report(_sample_ace_report())
        counts, rules = summarize_violations(violations)
        fake_result = AceResult(
            available=True,
            ok=False,
            returncode=0,
            output="info: Done.",
            command="ace --outdir ... out.epub",
            version="1.4.6",
            violations=violations,
            counts=counts,
            rules=rules,
            report_found=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            _folder, epub_path = _build_epub(Path(tmp))
            with patch("epub_audit_rules.run_ace", return_value=fake_result) as mocked:
                report = audit_epub_bytes(
                    epub_path.read_bytes(), "out.epub", run_ace=True
                )
            mocked.assert_called_once()
            self.assertTrue(report["ace"]["available"])
            self.assertEqual(report["ace"]["version"], "1.4.6")
            self.assertEqual(report["ace"]["counts"]["total"], 2)
            ace_findings = [
                item for item in report["findings"] if item.get("source") == "ace"
            ]
            self.assertEqual(len(ace_findings), 2)
            by_code = {item["code"]: item for item in ace_findings}
            self.assertIn("ACE_IMAGE_ALT", by_code)
            self.assertEqual(by_code["ACE_IMAGE_ALT"]["severity"], "error")
            self.assertEqual(by_code["ACE_IMAGE_ALT"]["file"], "OEBPS/chap1.xhtml")
            self.assertIn("selector: img", by_code["ACE_IMAGE_ALT"]["message"])
            self.assertIn("kb.daisy.org", by_code["ACE_IMAGE_ALT"]["fix_hint"])
            self.assertIn("Ace by DAISY", by_code["ACE_IMAGE_ALT"]["criterion"])
            self.assertEqual(by_code["ACE_HEADING_ORDER"]["severity"], "warning")
            self.assertEqual(report["status"], "errors")

            markdown = audit_report_to_markdown(report)
            self.assertIn("## Ace by DAISY", markdown)
            self.assertIn("1 crítica(s)", markdown)
            self.assertIn("image-alt", markdown)
            self.assertIn("ACE_*", markdown)

    def test_ace_unavailable_adds_limitation_without_findings(self):
        unavailable = AceResult(
            available=False,
            ok=False,
            returncode=None,
            output="No se encontró Ace by DAISY (comando 'ace').",
            counts={"critical": 0, "serious": 0, "moderate": 0, "minor": 0, "total": 0},
        )
        with tempfile.TemporaryDirectory() as tmp:
            _folder, epub_path = _build_epub(Path(tmp))
            with patch("epub_audit_rules.run_ace", return_value=unavailable):
                report = audit_epub_bytes(
                    epub_path.read_bytes(),
                    "out.epub",
                    run_ace=True,
                    ace_path="no-existe",
                )
            self.assertFalse(report["ace"]["available"])
            self.assertFalse(
                any(item.get("source") == "ace" for item in report["findings"])
            )
            self.assertTrue(
                any("Ace by DAISY no disponible" in item for item in report["limitations"])
            )
            markdown = audit_report_to_markdown(report)
            self.assertIn("## Ace by DAISY", markdown)
            self.assertIn("No disponible", markdown)

    @unittest.skipUnless(
        find_ace_executable() is not None,
        "Ace by DAISY no está instalado en este entorno",
    )
    def test_real_ace_runs_on_generated_epub(self):
        with tempfile.TemporaryDirectory() as tmp:
            _folder, epub_path = _build_epub(Path(tmp))
            report = audit_epub_bytes(
                epub_path.read_bytes(),
                "out.epub",
                run_ace=True,
            )
            ace = report["ace"]
            self.assertIsNotNone(ace)
            self.assertTrue(ace["available"], ace.get("output"))
            self.assertEqual(ace["returncode"], 0, ace.get("output"))
            self.assertTrue(ace["report_found"])
            self.assertTrue(ace["version"])
            self.assertIn("total", ace["counts"])
            self.assertEqual(ace["counts"]["total"], len(ace["violations"]))


if __name__ == "__main__":
    unittest.main()
