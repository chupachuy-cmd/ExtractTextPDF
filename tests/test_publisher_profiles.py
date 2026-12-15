"""Pruebas de los perfiles editoriales para la página de legales."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import publisher_profiles as pp


class TestPublisherProfiles(unittest.TestCase):
    def test_builtin_profile_for_comunicacion_cientifica(self):
        profiles = pp.load_profiles()
        self.assertEqual(
            profiles["comunicacion_cientifica"]["default_legal_page"], 6
        )
        self.assertEqual(pp.default_legal_page("comunicacion_cientifica"), 6)
        self.assertEqual(
            pp.match_publisher("Ediciones Comunicación Científica, S.A. de C.V."),
            "comunicacion_cientifica",
        )
        self.assertEqual(pp.match_publisher("Otra editorial cualquiera"), "auto")
        self.assertIn("pág. 6", pp.profile_label("comunicacion_cientifica"))

    def test_json_profile_overrides_and_adds_publisher(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legal_profiles.json"
            path.write_text(
                json.dumps(
                    {
                        "profiles": {
                            "uned": {
                                "label": "Editorial UNED",
                                "default_legal_page": 8,
                                "match": ["uned", "universidad estatal a distancia"],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            profiles = pp.load_profiles(path)
            self.assertEqual(profiles["uned"]["default_legal_page"], 8)
            self.assertIn("comunicacion_cientifica", profiles)
            self.assertIn("auto", profiles)
            self.assertEqual(pp.default_legal_page("uned", path), 8)
            self.assertEqual(
                pp.match_publisher("UNED · Editorial", path), "uned"
            )


if __name__ == "__main__":
    unittest.main()
