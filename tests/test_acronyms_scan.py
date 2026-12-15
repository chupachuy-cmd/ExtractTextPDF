"""Pruebas del escáner de siglas en PDFs."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import scan_acronyms as scan  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestAcronymScan(unittest.TestCase):
    def test_initials_score(self):
        self.assertGreaterEqual(
            scan._initials_score("UNAM", "Universidad Nacional Autónoma de México"),
            0.75,
        )
        self.assertGreaterEqual(
            scan._initials_score("GEI", "Gases de Efecto Invernadero"),
            0.75,
        )

    def test_bad_definition_is_rejected(self):
        ok, _reason = scan._valid_definition(
            "TIC",
            "Las actividades, juegos didácticos, materiales diversos y el uso de las tecnologías",
        )
        self.assertFalse(ok)

    def test_definition_with_parentheses_is_accepted(self):
        ok, _reason = scan._valid_definition(
            "UNAM", "Universidad Nacional Autónoma de México"
        )
        self.assertTrue(ok)

    def test_split_words_are_joined(self):
        self.assertEqual(
            scan._join_split_words_in_line("Food and Agricul ture Organization"),
            "Food and Agriculture Organization",
        )
        self.assertEqual(
            scan._join_split_words_in_line("Siste ma Nacional"),
            "Sistema Nacional",
        )

    def test_best_suffix_discards_context(self):
        suffix, score = scan._best_suffix(
            "ONU", "Tierra-patria. Kairós. Organización de las Naciones Unidas"
        )
        self.assertEqual(suffix, "Organización de las Naciones Unidas")
        self.assertGreaterEqual(score, 0.75)

    def test_noise_lines(self):
        self.assertTrue(scan._is_noise_line("L O S   E S T U D I O S"))
        self.assertTrue(scan._is_noise_line("PERSPECTIVA GENERAL"))
        self.assertFalse(
            scan._is_noise_line("La UNAM publicó un resultado en 2024.")
        )

    def test_uppercase_line_break_is_joined(self):
        self.assertEqual(
            scan._join_uppercase_breaks("DEMOCRATIZACI\nÓN\n"),
            "DEMOCRATIZACIÓN",
        )

    def test_token_filters(self):
        self.assertTrue(scan._token_ok("UNAM"))
        self.assertFalse(scan._token_ok("DOI.ORG"))
        self.assertFalse(scan._token_ok("BY-NC-ND"))
        self.assertFalse(scan._token_ok("EL"))

    @unittest.skipUnless(
        (ROOT / "acronyms" / "global.json").exists(), "Falta la base de siglas"
    )
    def test_approved_entries_are_complete(self):
        data = json.loads(
            (ROOT / "acronyms" / "global.json").read_text(encoding="utf-8")
        )
        approved = [
            entry
            for entry in data["entries"].values()
            if entry["status"] == "approved"
        ]
        self.assertGreater(len(approved), 0)
        for entry in approved:
            self.assertTrue(entry["expansion"])
            self.assertTrue(entry["reviewed_at"])
            self.assertEqual(entry["confidence"], 1.0)


if __name__ == "__main__":
    unittest.main()
