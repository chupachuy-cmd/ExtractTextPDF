"""Pruebas de la Fase 2: dominio curado y reglas editoriales."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_acronym_domain as builder  # noqa: E402
from acronym_sources import common  # noqa: E402


def _candidate(expansion, source="nist-csrc"):
    store = {}
    common.add_candidate(store, expansion, source=source)
    return common.finalize_candidates(store)[0]


def _idx_entry(
    expansion,
    *,
    status="proposed",
    source="nist-csrc",
    candidates=None,
    provenance=None,
    references=None,
    source_url=None,
):
    return {
        "acronym": "",
        "expansion": expansion,
        "status": status,
        "type": "sigla",
        "language": "en",
        "category": "tecnología",
        "glossary": True,
        "confidence": 0.9,
        "source": source,
        "source_url": source_url or ("https://example.org/" + expansion[:5]),
        "references": list(references or []),
        "variants": [],
        "provenance": provenance or [],
        "notes": "",
        "candidates": candidates or [],
    }


def _editorial(allow=None, resolve=None, deny=None):
    return {
        "schema": 1,
        "reviewed_at": "2026-12-27",
        "reviewed_by": "test",
        "allow": allow or {},
        "resolve": resolve or {},
        "deny": deny or [],
    }


class TestEditorialValidation(unittest.TestCase):
    def test_valid_editorial_passes(self):
        entries = {
            "TLS": _idx_entry("Transport Layer Security"),
            "API": _idx_entry(
                "Application Programming Interface",
                status="ambiguous",
                candidates=[
                    _candidate("Application Programming Interface"),
                    _candidate("American Petroleum Institute"),
                ],
            ),
        }
        editorial = _editorial(
            allow={"TLS": "Transport Layer Security"},
            resolve={"API": {"expansion": "Application Programming Interface"}},
            deny=["IV"],
        )
        self.assertEqual(builder.validate_editorial(editorial, entries), [])

    def test_errors_are_reported(self):
        entries = {
            "TLS": _idx_entry("Transport Layer Security"),
            "API": _idx_entry(
                "Application Programming Interface",
                status="ambiguous",
                candidates=[_candidate("Application Programming Interface")],
            ),
            "DES": _idx_entry("Data Encryption Standard", status="excluded"),
        }
        editorial = _editorial(
            allow={
                "TLS": "Transport Security Layer",
                "API": "Application Programming Interface",
                "NOPE": "No Existe",
                "DES": "Data Encryption Standard",
            },
            resolve={
                "TLS": {"expansion": "Transport Layer Security"},
                "API": {"expansion": "Application Interface"},
            },
            deny=["TLS", "IV"],
        )
        errors = builder.validate_editorial(editorial, entries)
        text = "\n".join(errors)
        self.assertIn("TLS", text)
        self.assertIn("allow espera", text)
        self.assertIn("allow sobre estado 'ambiguous'", text)
        self.assertIn("NOPE: allow pero no existe", text)
        self.assertIn("DES: allow sobre estado 'excluded'", text)
        self.assertIn("resolve sobre estado 'proposed'", text)
        self.assertIn("no coincide con ningún candidato", text)
        self.assertIn("allow y en resolve", text)
        self.assertIn("deny", text)


class TestBuildDomain(unittest.TestCase):
    def _index(self):
        entries = {
            "ACK": _idx_entry(
                "Acknowledgement",
                status="approved",
                source="nist-csrc+wikipedia-it",
            ),
            "TLS": _idx_entry("Transport Layer Security"),
            "UNLISTED": _idx_entry("Unlisted Meaning"),
            "RADIUS": _idx_entry(
                "Remote Authentication Dial-In User Service",
                source="wikipedia-it",
                provenance=[
                    {
                        "source": "wikipedia-it",
                        "expansion": "Remote Authentication Dial-In User Service",
                        "url": "https://wiki/radius",
                        "references": ["RFC 2865"],
                    }
                ],
                references=["RFC 2865"],
            ),
            "NOREF": _idx_entry(
                "Something Without Reference",
                source="wikipedia-it",
                provenance=[
                    {
                        "source": "wikipedia-it",
                        "expansion": "Something Without Reference",
                        "url": "https://wiki/noref",
                        "references": [],
                    }
                ],
            ),
            "API": _idx_entry(
                "Application Programming Interface",
                status="ambiguous",
                source="nist-csrc+wikipedia-it",
                candidates=[
                    _candidate("Application Programming Interface", "nist-csrc"),
                    _candidate("Application Programming Interface", "wikipedia-it"),
                    _candidate("American Petroleum Institute", "nist-csrc"),
                ],
            ),
            "MAC": _idx_entry(
                "Media Access Control",
                status="ambiguous",
                candidates=[
                    _candidate("Media Access Control"),
                    _candidate("Message Authentication Code"),
                ],
            ),
            "DES": _idx_entry(
                "Data Encryption Standard",
                status="ambiguous",
                candidates=[
                    _candidate("Data Encryption Standard"),
                    _candidate("Digital Encryption Standard"),
                ],
            ),
            "ACE": _idx_entry("Access Control Entry"),
            "DENIED": _idx_entry("Denied Meaning"),
            "EXCLUDED": _idx_entry("Obsolescent", status="excluded"),
            "NOEXP": _idx_entry("", status="candidate"),
            "GLOBALAPP": _idx_entry("Global Approved External"),
        }
        return {
            "schema": 1,
            "generated_at": "2026-12-27T00:00:00+00:00",
            "counts": {"approved": 1, "proposed": 5, "ambiguous": 3, "excluded": 1},
            "entries": entries,
        }

    def _editorial(self):
        return _editorial(
            allow={"TLS": "Transport Layer Security"},
            resolve={
                "API": {"expansion": "Application Programming Interface", "note": "API web."},
                "MAC": {"expansion": "Media Access Control", "note": "Redes."},
            },
            deny=["DENIED"],
        )

    def _existing(self):
        return {
            "GLOBALAPP": {
                "layer": "global.json",
                "status": "approved",
                "expansion": "Global Approved Local",
            },
            "ACE": {
                "layer": "global.json",
                "status": "proposed",
                "expansion": "aprendizaje colaborativo por equipos",
            },
            "OTRO": {
                "layer": "domains/otro.json",
                "status": "approved",
                "expansion": "Otro dominio",
            },
        }

    def test_selection_rules(self):
        entries, report = builder.build_domain(
            self._index(), self._editorial(), self._existing()
        )
        self.assertEqual(set(entries), {"ACK", "TLS", "RADIUS", "API", "MAC"})
        self.assertEqual(entries["ACK"]["curation_tier"], "acuerdo_fuentes")
        self.assertEqual(entries["TLS"]["expansion"], "Transport Layer Security")
        self.assertEqual(entries["TLS"]["curation_tier"], "curaduria_allow")
        self.assertEqual(
            entries["RADIUS"]["curation_tier"], "wikipedia_con_referencia"
        )
        self.assertEqual(entries["API"]["expansion"], "Application Programming Interface")
        self.assertEqual(entries["API"]["curation_tier"], "curaduria_resolve")
        self.assertIn("API web.", entries["API"]["notes"])
        self.assertIn("American Petroleum Institute", entries["API"]["notes"])
        self.assertEqual(
            entries["API"]["reviewed_candidates"],
            ["Application Programming Interface", "American Petroleum Institute"],
        )
        self.assertEqual(entries["MAC"]["expansion"], "Media Access Control")
        for key, entry in entries.items():
            self.assertEqual(entry["status"], "approved")
            self.assertEqual(entry["confidence"], 1.0)
            self.assertEqual(entry["reviewed_at"], "2026-12-27")
            self.assertTrue(entry["expansion"])
            self.assertNotIn("<", entry["expansion"])
            self.assertNotIn(">", entry["expansion"])

        self.assertNotIn("UNLISTED", entries)
        self.assertNotIn("NOREF", entries)
        self.assertNotIn("DES", entries)
        self.assertNotIn("ACE", entries)
        self.assertNotIn("GLOBALAPP", entries)
        self.assertNotIn("DENIED", entries)
        self.assertNotIn("EXCLUDED", entries)
        self.assertNotIn("NOEXP", entries)

        self.assertEqual(report["tiers"]["acuerdo_fuentes"], 1)
        self.assertEqual(report["tiers"]["curaduria_allow"], 1)
        self.assertEqual(report["tiers"]["curaduria_resolve"], 2)
        self.assertEqual(report["tiers"]["wikipedia_con_referencia"], 1)
        conflict_keys = {row["sigla"] for row in report["local_conflicts"]}
        self.assertEqual(conflict_keys, {"GLOBALAPP", "ACE"})

    def test_global_candidate_without_expansion_can_be_promoted(self):
        index = {
            "entries": {"TLS": _idx_entry("Transport Layer Security")}
        }
        existing = {
            "TLS": {"layer": "global.json", "status": "candidate", "expansion": ""}
        }
        entries, report = builder.build_domain(
            index,
            _editorial(allow={"TLS": "Transport Layer Security"}),
            existing,
        )
        self.assertIn("TLS", entries)
        self.assertEqual(report["local_conflicts"], [])

    def test_nist_definition_selection_prefers_expansion_term(self):
        nist_glossary = {
            "terms": [
                {
                    "term": "MAC",
                    "link": "https://csrc.nist.gov/glossary/term/mac",
                    "definitions": [
                        {
                            "text": "A means of restricting access to system resources based on the sensitivity of information and formal authorization of entities.",
                            "sources": [
                                {
                                    "text": "NIST SP 800-44",
                                    "underTerm": "mandatory access control (MAC)",
                                }
                            ],
                        }
                    ],
                },
                {
                    "term": "Media Access Control (MAC)",
                    "link": "https://csrc.nist.gov/glossary/term/media_access_control",
                    "definitions": [
                        {
                            "text": "See Media Access Control (MAC).",
                            "sources": [{"text": "NIST SP 800-63"}],
                        },
                        {
                            "text": "A unique 48-bit value that is assigned to a particular wireless network interface by the manufacturer.",
                            "sources": [
                                {
                                    "text": "NIST SP 800-121 Rev. 2",
                                    "link": "https://doi.org/10.6028/NIST.SP.800-121r2",
                                },
                                {"text": "NIST SP 800-48", "note": "[Withdrawn]"},
                            ],
                        },
                        {
                            "text": "An obsolete description of media access control that must not be selected because its only source is superseded.",
                            "sources": [
                                {"text": "NIST SP 800-1", "note": "[Superseded]"}
                            ],
                        },
                    ],
                },
            ]
        }
        nist_acronyms = {
            "MAC": {
                "candidates": [
                    {
                        "normalized": "media access control",
                        "expansion": "Media Access Control",
                        "origins": [
                            {
                                "source": "nist-csrc",
                                "url": "https://csrc.nist.gov/glossary/term/media_access_control",
                            },
                            {
                                "source": "nist-csrc",
                                "url": "https://csrc.nist.gov/glossary/term/mac",
                            },
                        ],
                    }
                ]
            }
        }
        index = {
            "entries": {
                "MAC": _idx_entry(
                    "Media Access Control",
                    status="ambiguous",
                    candidates=[
                        _candidate("Media Access Control"),
                        _candidate("Message Authentication Code"),
                    ],
                    source_url="https://csrc.nist.gov/glossary/term/mac",
                )
            }
        }
        editorial = _editorial(
            resolve={
                "MAC": {
                    "expansion": "Media Access Control",
                    "note": "Redes.",
                }
            }
        )
        entries, report = builder.build_domain(
            index,
            editorial,
            {},
            nist_glossary=nist_glossary,
            nist_acronyms=nist_acronyms,
        )
        definition = entries["MAC"]["definition"]
        self.assertEqual(
            definition["text"],
            "A unique 48-bit value that is assigned to a particular wireless network interface by the manufacturer.",
        )
        self.assertEqual(
            [source["text"] for source in definition["sources"]],
            ["NIST SP 800-121 Rev. 2"],
        )
        self.assertEqual(
            definition["term_link"],
            "https://csrc.nist.gov/glossary/term/media_access_control",
        )
        self.assertEqual(report["with_definition"], 1)
        self.assertEqual(report["without_definition"], 0)

    def test_definition_selection_filters_stubs_and_superseded(self):
        nist_glossary = {
            "terms": [
                {
                    "term": "TLS",
                    "link": "https://csrc.nist.gov/glossary/term/tls",
                    "definitions": [
                        {
                            "text": "See Transport Layer Security (TLS) for a complete description.",
                            "sources": [{"text": "NIST SP 800-63"}],
                        },
                        {
                            "text": "Short superseded definition that must be ignored because it is not current.",
                            "sources": [
                                {"text": "NIST SP 800-63-3", "note": "[Superseded]"}
                            ],
                        },
                        {
                            "text": "A security protocol that provides privacy and data integrity between two communicating applications over a network.",
                            "sources": [
                                {
                                    "text": "NIST SP 800-52 Rev. 2",
                                    "underTerm": "transport layer security (TLS) protocol",
                                }
                            ],
                        },
                    ],
                }
            ]
        }
        index = {"entries": {"TLS": _idx_entry("Transport Layer Security")}}
        nist_acronyms = {
            "TLS": {
                "candidates": [
                    {
                        "normalized": "transport layer security",
                        "expansion": "Transport Layer Security",
                        "origins": [
                            {
                                "source": "nist-csrc",
                                "url": "https://csrc.nist.gov/glossary/term/tls",
                            }
                        ],
                    }
                ]
            }
        }
        entries, report = builder.build_domain(
            index,
            _editorial(allow={"TLS": "Transport Layer Security"}),
            {},
            nist_glossary=nist_glossary,
            nist_acronyms=nist_acronyms,
        )
        self.assertIn("security protocol", entries["TLS"]["definition"]["text"])
        self.assertEqual(report["with_definition"], 1)

        no_def, no_def_report = builder.build_domain(
            index,
            _editorial(allow={"TLS": "Transport Layer Security"}),
            {},
        )
        self.assertNotIn("definition", no_def["TLS"])
        self.assertEqual(no_def_report["with_definition"], 0)

    def test_invalid_editorial_raises(self):
        index = {"entries": {"TLS": _idx_entry("Transport Layer Security")}}
        with self.assertRaises(builder.CurationError):
            builder.build_domain(
                index,
                _editorial(allow={"TLS": "Otra cosa"}),
                {},
            )


class TestDomainScript(unittest.TestCase):
    def _write_fixture(self, base: Path):
        (base / "external").mkdir(parents=True)
        (base / "curation").mkdir(parents=True)
        (base / "sources").mkdir(parents=True)
        (base / "domains").mkdir(parents=True)
        index = {
            "schema": 1,
            "generated_at": "2026-12-27T00:00:00+00:00",
            "counts": {"proposed": 1, "approved": 1},
            "entries": {
                "ACK": _idx_entry(
                    "Acknowledgement", status="approved", source="nist-csrc+wikipedia-it"
                ),
                "TLS": _idx_entry("Transport Layer Security"),
            },
        }
        (base / "external" / "acronyms_index.json").write_text(
            json.dumps(index), encoding="utf-8"
        )
        (base / "curation" / "informatica_editorial.json").write_text(
            json.dumps(_editorial(allow={"TLS": "Transport Layer Security"})),
            encoding="utf-8",
        )
        (base / "global.json").write_text(
            json.dumps({"entries": {}}), encoding="utf-8"
        )
        (base / "sources" / "wikipedia-it.lock.json").write_text(
            json.dumps(
                {
                    "revid": 1,
                    "attribution": "Wikipedia contributors, prueba, CC BY-SA 4.0",
                }
            ),
            encoding="utf-8",
        )
        (base / "external" / "revision.csv").write_text(
            "sigla,estado,motivo,expansion,candidatos,fuentes,url\n"
            "MAC,ambiguous,múltiples expansiones,Media Access Control,"
            "Media Access Control [nist-csrc],nist-csrc,https://example.org/mac\n",
            encoding="utf-8-sig",
        )

    def test_cli_writes_and_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._write_fixture(base)
            self.assertEqual(builder.main(["--acronyms-dir", str(base)]), 0)
            domain = json.loads(
                (base / "domains" / "nist-csrc.json").read_text(encoding="utf-8")
            )
            self.assertEqual(domain["count"], 2)
            self.assertEqual(domain["tiers"], {"acuerdo_fuentes": 1, "curaduria_allow": 1})
            self.assertIn("Wikipedia contributors", domain["attribution"])
            self.assertTrue((base / "external" / "curation_report.json").is_file())
            self.assertTrue((base / "external" / "revision_pending.csv").is_file())
            self.assertEqual(builder.main(["--acronyms-dir", str(base), "--check"]), 0)
            # Si cambia el índice, --check debe fallar.
            index_path = base / "external" / "acronyms_index.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            index["generated_at"] = "2026-12-28T00:00:00+00:00"
            index_path.write_text(json.dumps(index), encoding="utf-8")
            self.assertEqual(builder.main(["--acronyms-dir", str(base), "--check"]), 1)

    def test_cli_without_index_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(builder.main(["--acronyms-dir", tmp]), 1)


class TestCuratedArtifacts(unittest.TestCase):
    def setUp(self):
        self.base = ROOT / "acronyms"
        self.domain_path = self.base / "domains" / "nist-csrc.json"
        if not self.domain_path.is_file():
            self.skipTest("Aún no se generó acronyms/domains/nist-csrc.json")
        self.domain = json.loads(self.domain_path.read_text(encoding="utf-8"))

    def test_domain_invariants(self):
        entries = self.domain["entries"]
        self.assertGreaterEqual(len(entries), 100)
        self.assertEqual(self.domain["count"], len(entries))
        self.assertIn("CC BY-SA 4.0", self.domain["attribution"])
        for key, entry in entries.items():
            self.assertEqual(entry["acronym"], key)
            self.assertEqual(entry["status"], "approved")
            self.assertEqual(entry["confidence"], 1.0)
            self.assertTrue(entry["expansion"])
            self.assertNotIn("<", entry["expansion"])
            self.assertNotIn(">", entry["expansion"])
            self.assertTrue(entry["reviewed_at"])
            self.assertTrue(entry["reviewed_by"])
            self.assertTrue(entry["source"])
            self.assertIn(entry["curation_tier"], {
                "acuerdo_fuentes",
                "curaduria_allow",
                "curaduria_resolve",
                "wikipedia_con_referencia",
            })

    def test_definitions_are_complete_and_citable(self):
        with_def = [
            (key, entry)
            for key, entry in self.domain["entries"].items()
            if entry.get("definition")
        ]
        self.assertGreaterEqual(len(with_def), 80)
        self.assertEqual(self.domain.get("with_definition"), len(with_def))
        report = json.loads(
            (self.base / "external" / "curation_report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(report.get("with_definition"), len(with_def))
        for key, entry in with_def:
            definition = entry["definition"]
            text = definition["text"]
            self.assertGreaterEqual(len(text), 40, key)
            self.assertNotIn("<", text, key)
            self.assertNotIn(">", text, key)
            self.assertFalse(text.lower().startswith("see "), key)
            self.assertTrue(definition.get("term_link", "").startswith("https://csrc.nist.gov/glossary/term/"), key)
            self.assertTrue(definition.get("sources"), key)
            for source in definition["sources"]:
                self.assertTrue(source.get("text"), key)
                note = source.get("note", "")
                self.assertNotIn("superseded", note.lower(), key)
                self.assertNotIn("withdrawn", note.lower(), key)

    def test_does_not_shadow_local_meanings(self):
        global_entries = json.loads(
            (self.base / "global.json").read_text(encoding="utf-8")
        )["entries"]
        for key, entry in self.domain["entries"].items():
            local = global_entries.get(key)
            if not local:
                continue
            # Solo se permite solapar con candidatos sin expansión.
            self.assertEqual(local.get("status"), "candidate", key)
            self.assertEqual(common.clean_text(local.get("expansion", "")), "", key)

    def test_pipeline_loads_domain_without_changing_global(self):
        import acronyms  # noqa: PLC0415

        entries = acronyms.load_entries(self.base / "global.json")
        global_entries = json.loads(
            (self.base / "global.json").read_text(encoding="utf-8")
        )["entries"]
        for key, entry in global_entries.items():
            if entry.get("status") == "approved":
                self.assertEqual(entries.get(key), entry["expansion"], key)
        loaded = sum(1 for key in self.domain["entries"] if key in entries)
        self.assertEqual(loaded, len(self.domain["entries"]))

    def test_curation_report_and_check(self):
        report = json.loads(
            (self.base / "external" / "curation_report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(report["count"], self.domain["count"])
        self.assertEqual(report["tiers"], self.domain["tiers"])
        conflict_keys = {row["sigla"] for row in report["local_conflicts"]}
        self.assertFalse(conflict_keys & set(self.domain["entries"]))
        pending = self.base / "external" / "revision_pending.csv"
        revision = self.base / "external" / "revision.csv"
        if pending.is_file() and revision.is_file():
            self.assertLessEqual(
                pending.read_text(encoding="utf-8-sig").count("\n"),
                revision.read_text(encoding="utf-8-sig").count("\n"),
            )
        self.assertEqual(builder.main(["--acronyms-dir", str(self.base), "--check"]), 0)


if __name__ == "__main__":
    unittest.main()
