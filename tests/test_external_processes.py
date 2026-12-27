"""Pruebas con stubs de procesos externos (EPUBCheck y Ace by DAISY)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ace_validate import run_ace
from epub_validate import EpubCheckResult, run_epubcheck

VALID_ACE_REPORT = {
    "earl:assertedBy": {
        "doap:release": {"doap:revision": "1.4.6"},
    },
    "assertions": [
        {
            "earl:testSubject": {"url": "chap.xhtml"},
            "assertions": [
                {
                    "earl:test": {
                        "earl:impact": "serious",
                        "dct:title": "image-alt",
                        "dct:description": "Falta alt",
                    },
                    "earl:result": {
                        "earl:outcome": "fail",
                        "dct:description": "Imagen sin alt",
                    },
                }
            ],
        }
    ],
}


class TestEpubCheckProcess(unittest.TestCase):
    def _patches(self, tmp: Path):
        jar = tmp / "epubcheck.jar"
        java = tmp / "java.exe"
        return (
            patch("epub_validate.find_epubcheck_jar", return_value=jar),
            patch("epub_validate.find_java_executable", return_value=java),
        )

    def test_ok_and_nonzero_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "libro.epub"
            target.write_bytes(b"x")
            p_jar, p_java = self._patches(tmp_path)
            with p_jar, p_java, patch("epub_validate.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess(
                    args=[], returncode=0, stdout="ok", stderr=""
                )
                result = run_epubcheck(target)
                self.assertTrue(result.available)
                self.assertTrue(result.ok)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.output, "ok")
                command = run.call_args.args[0]
                self.assertNotIn("-m", command)
                self.assertEqual(command[-1], str(target))

                run.return_value = subprocess.CompletedProcess(
                    args=[], returncode=2, stdout="out ", stderr="err"
                )
                result = run_epubcheck(tmp_path)
                self.assertTrue(result.available)
                self.assertFalse(result.ok)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.output, "out err")
                self.assertIn("-m", run.call_args.args[0])

    def test_timeout_is_configurable_by_argument_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "libro.epub"
            target.write_bytes(b"x")
            p_jar, p_java = self._patches(tmp_path)
            with p_jar, p_java, patch("epub_validate.subprocess.run") as run:
                run.side_effect = subprocess.TimeoutExpired(cmd="java", timeout=7)
                result = run_epubcheck(target, timeout=7)
                self.assertTrue(result.available)
                self.assertFalse(result.ok)
                self.assertIsNone(result.returncode)
                self.assertIn("7 segundos", result.output)
                self.assertEqual(run.call_args.kwargs["timeout"], 7)

                run.side_effect = None
                run.return_value = subprocess.CompletedProcess(
                    args=[], returncode=0, stdout="", stderr=""
                )
                with patch.dict(os.environ, {"EPUBCHECK_TIMEOUT": "37"}):
                    run_epubcheck(target)
                self.assertEqual(run.call_args.kwargs["timeout"], 37)
                with patch.dict(os.environ, {"EPUBCHECK_TIMEOUT": "37"}):
                    run_epubcheck(target, timeout=5)
                self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_missing_java_and_execution_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "libro.epub"
            target.write_bytes(b"x")
            with patch("epub_validate.find_epubcheck_jar", return_value=tmp_path / "j.jar"), patch(
                "epub_validate.find_java_executable", return_value=None
            ):
                result = run_epubcheck(target)
            self.assertFalse(result.available)
            self.assertIn("No se encontró Java", result.output)

            p_jar, p_java = self._patches(tmp_path)
            with p_jar, p_java, patch(
                "epub_validate.subprocess.run", side_effect=OSError("boom")
            ):
                result = run_epubcheck(target)
            self.assertTrue(result.available)
            self.assertFalse(result.ok)
            self.assertIn("No se pudo ejecutar EPUBCheck", result.output)


class TestAceProcess(unittest.TestCase):
    def _fake_run(self, report_content: str | None, returncode: int = 0):
        def fake_run(command, **kwargs):
            outdir = Path(command[command.index("--outdir") + 1])
            outdir.mkdir(parents=True, exist_ok=True)
            if report_content is not None:
                (outdir / "report.json").write_text(
                    report_content, encoding="utf-8"
                )
            return subprocess.CompletedProcess(
                args=command,
                returncode=returncode,
                stdout="salida ace",
                stderr="",
            )

        return fake_run

    def _run(self, tmp_path: Path, fake_run, **kwargs):
        target = tmp_path / "libro.epub"
        target.write_bytes(b"x")
        exe = tmp_path / "ace.cmd"
        exe.write_text("@echo off\n", encoding="utf-8")
        with patch("ace_validate.find_ace_executable", return_value=exe), patch(
            "ace_validate._build_command",
            side_effect=lambda exe, args: (["ace", *args], exe),
        ), patch("ace_validate._ace_environment", return_value={}), patch(
            "ace_validate.subprocess.run", side_effect=fake_run
        ) as mocked:
            result = run_ace(target, **kwargs)
        return result, mocked

    def test_valid_report_produces_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            result, _ = self._run(
                tmp_path, self._fake_run(json.dumps(VALID_ACE_REPORT), 1)
            )
            self.assertTrue(result.available)
            self.assertFalse(result.ok)
            self.assertEqual(result.returncode, 1)
            self.assertTrue(result.report_found)
            self.assertEqual(result.version, "1.4.6")
            self.assertEqual(result.counts["total"], 1)
            self.assertEqual(result.violations[0]["rule"], "image-alt")

    def test_corrupt_json_and_missing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            result, _ = self._run(tmp_path, self._fake_run("{roto", 0))
            self.assertTrue(result.available)
            self.assertFalse(result.ok)
            self.assertTrue(result.report_found)
            self.assertIn("No se pudo leer el report.json", result.output)

            result, _ = self._run(tmp_path, self._fake_run(None, 0))
            self.assertTrue(result.available)
            self.assertFalse(result.ok)
            self.assertFalse(result.report_found)
            self.assertEqual(result.returncode, 0)
            self.assertIn("no generó report.json", result.output)

    def test_timeout_env_and_missing_ace(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            def timeout_run(command, **kwargs):
                raise subprocess.TimeoutExpired(cmd=command, timeout=kwargs["timeout"])

            result, mocked = self._run(tmp_path, timeout_run, timeout=9)
            self.assertTrue(result.available)
            self.assertFalse(result.ok)
            self.assertIsNone(result.returncode)
            self.assertIn("9 segundos", result.output)
            self.assertEqual(mocked.call_args.kwargs["timeout"], 9)

            with patch.dict(os.environ, {"ACE_TIMEOUT": "44"}):
                _, mocked = self._run(
                    tmp_path,
                    self._fake_run(json.dumps(VALID_ACE_REPORT), 0),
                )
            self.assertEqual(mocked.call_args.kwargs["timeout"], 44)

        with patch("ace_validate.find_ace_executable", return_value=None):
            result = run_ace("no-existe.epub")
        self.assertFalse(result.available)
        self.assertIn("No se encontró Ace", result.output)

    def test_service_forwards_timeouts(self):
        import io
        import zipfile

        from ace_validate import AceResult
        from epub_audit_service import audit_epub_bytes

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            info = zipfile.ZipInfo("mimetype")
            info.compress_type = zipfile.ZIP_STORED
            zf.writestr(info, "application/epub+zip")
            zf.writestr(
                "META-INF/container.xml",
                """<?xml version="1.0"?><container version="1.0"
                xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
                <rootfiles><rootfile full-path="OEBPS/content.opf"
                media-type="application/oebps-package+xml"/></rootfiles></container>""",
            )
            zf.writestr(
                "OEBPS/content.opf",
                """<?xml version="1.0"?><package version="3.0"
                xmlns="http://www.idpf.org/2007/opf"
                unique-identifier="uid"><metadata
                xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:identifier id="uid">urn:uuid:1</dc:identifier>
                <dc:title>Libro</dc:title><dc:language>es</dc:language>
                </metadata><manifest/><spine/></package>""",
            )
        data = buffer.getvalue()
        epubcheck_unavailable = EpubCheckResult(
            available=False,
            ok=False,
            returncode=None,
            output="sin java",
            command="java",
        )
        ace_unavailable = AceResult(
            available=False,
            ok=False,
            returncode=None,
            output="sin ace",
            counts={"critical": 0, "serious": 0, "moderate": 0, "minor": 0, "total": 0},
        )
        with patch(
            "epub_audit_rules.run_epubcheck",
            return_value=epubcheck_unavailable,
        ) as mocked_ec, patch(
            "epub_audit_rules.run_ace", return_value=ace_unavailable
        ) as mocked_ace:
            audit_epub_bytes(
                data,
                "libro.epub",
                run_epubcheck=True,
                epubcheck_timeout=12,
                run_ace=True,
                ace_timeout=34,
            )
        self.assertEqual(mocked_ec.call_args.kwargs["timeout"], 12)
        self.assertEqual(mocked_ace.call_args.kwargs["timeout"], 34)


if __name__ == "__main__":
    unittest.main()
