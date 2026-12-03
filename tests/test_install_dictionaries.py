"""Pruebas de la instalación offline de diccionarios (ZIP)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import dictionary_manager as dm

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "scripts" / "install_dictionaries.py"


def _load_installer():
    spec = importlib.util.spec_from_file_location(
        "install_dictionaries", INSTALLER
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("es_ES.aff", "SET UTF-8\n")
        archive.writestr("es_ES.dic", "3\nhola\nmundo\nlibro\n")
        archive.writestr("LICENSE.txt", "Licencia de prueba\n")


class TestInstallFromZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dest = self.root / "dictionaries"
        self.zip_path = self.root / "es.zip"
        _make_zip(self.zip_path)
        self.installer = _load_installer()

    def tearDown(self):
        dm.clear_cache()
        self.tmp.cleanup()

    def test_install_zip_creates_manifest_and_files(self):
        count = self.installer.install_zip(
            self.zip_path, self.dest, force=False
        )
        self.assertEqual(count, 1)
        manifest = json.loads(
            (self.dest / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("es", manifest["dictionaries"])
        item = manifest["dictionaries"]["es"]
        self.assertEqual(item["locale"], "es_ES")
        self.assertEqual(item["words"], 3)
        self.assertTrue((self.dest / item["aff"]).is_file())
        self.assertTrue((self.dest / item["dic"]).is_file())
        self.assertTrue((self.dest / item["license_file"]).is_file())

    def test_install_zip_is_usable_by_manager(self):
        self.installer.install_zip(self.zip_path, self.dest, force=False)
        self.assertEqual(dm.resolve("es-MX", self.dest).locale, "es_ES")
        if dm.spylls_available():
            self.assertTrue(dm.known_word("es", "hola", self.dest))
            self.assertFalse(dm.known_word("es", "paper", self.dest))
        self.assertEqual(dm.verify(dest=self.dest), [])

    def test_verify_detects_corruption_and_force_repairs(self):
        self.installer.install_zip(self.zip_path, self.dest, force=False)
        dic = self.dest / "es_ES" / "es_ES.dic"
        dic.write_text("1\ncorrupta\n", encoding="utf-8")
        self.assertTrue(dm.verify(dest=self.dest))

        self.installer.install_zip(self.zip_path, self.dest, force=True)
        self.assertEqual(dm.verify(dest=self.dest), [])

    def test_zip_without_dictionary_pair_is_rejected(self):
        empty = self.root / "vacio.zip"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("README.txt", "nada")
        with self.assertRaises(SystemExit):
            self.installer.install_zip(empty, self.dest, force=False)


if __name__ == "__main__":
    unittest.main()
