"""Pruebas de la Fase 1: importación de fuentes externas de siglas."""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import import_acronym_sources as importer  # noqa: E402
from acronym_sources import common, nist_csrc, wikipedia_it  # noqa: E402


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

NIST_EXPORT = {
    "totalRecords": 5,
    "parentTerms": [
        {
            "term": "AES",
            "link": "https://csrc.nist.gov/glossary/term/aes",
            "abbrSyn": [
                {
                    "text": "Advanced Encryption Standard",
                    "link": "https://csrc.nist.gov/glossary/term/advanced_encryption_standard",
                },
                {"text": "Advanced Encryption Standard (AES)"},
                {"text": "Advanced Encryption Standard (algorithm)"},
            ],
            "definitions": [
                {
                    "text": "A <i>cipher</i>.",
                    "sources": [
                        {
                            "text": "FIPS 197",
                            "link": "https://doi.org/10.6028/NIST.FIPS.197",
                        }
                    ],
                }
            ],
        },
        {
            "term": "XML Administration Protocol",
            "link": "https://csrc.nist.gov/glossary/term/xml_administration_protocol",
            "abbrSyn": [
                {
                    "text": "XAP",
                    "link": "https://csrc.nist.gov/glossary/term/xap",
                }
            ],
            "definitions": [
                {"text": "A protocol.", "sources": [{"text": "NISTIR 9999"}]}
            ],
        },
        {
            "term": "MAC",
            "link": "https://csrc.nist.gov/glossary/term/mac",
            "abbrSyn": ["Media Access Control", "Message Authentication Code"],
            "definitions": [{"text": "A code.", "sources": [{"text": "FIPS 198"}]}],
        },
        {
            "term": "H0",
            "link": "https://csrc.nist.gov/glossary/term/h0",
            "abbrSyn": [],
            "definitions": [{"text": "Un s\u00edmbolo.", "sources": []}],
        },
        {
            "term": "EOF",
            "link": "https://csrc.nist.gov/glossary/term/eof",
            "abbrSyn": ["End of File"],
            "definitions": [{"text": "Fin de archivo.", "sources": []}],
        },
    ],
}

WIKITEXT = """\
{| class="wikitable sortable" border="1"
|-
! scope="col" width="12%" | Abbreviation
! scope="col" width="40%" | Meaning
! scope="col" width="22%" | Primary Applicability<ref>nota</ref>
! scope="col" width="26%" | Normative Reference
|-
| [[Transmission Control Protocol|ACK]]
| Acknowledgement
| Transport
| RFC 793
|-
| [[Border Gateway Protocol|BGP]]
| Border Gateway Protocol (routing protocol)
| Internet Layer
| RFC 4271
|-
| [[RADIUS]]
| Remote Authentication Dial-In User Service
| Security
| RFC 2865
|-
| [[Category 5 cable|CAT]]
| Category (e.g. CAT-5 cable)
| Physical layer
| ANSI/TIA
|-
| gbps
| Gigabit per second
| Physical layer
| IEEE 802.3
|-
| [[CCITT]]
| Standards organization (obs.)
| Organization
| ITU-T
|-
| DAM
| Database activity monitoring
| Security
| [https://example.org/dam DAM ref]
|-
| [[Digital asset management|DAM]]
| Digital asset management
| Internet Layer
| [[Digital asset management]]
|-
| [[SYN (TCP)|SYN (TCP)]]
| Synchronization
| Link layer
| RFC 793
|-
| Wi-Fi
| An implementation of IEEE wireless standard 802.11
| Wireless
| [https://www.wi-fi.org/ Wi-Fi Alliance]
|-
| www
| World Wide Web
| Architecture
| W3C
|}
"""


def _record(
    key,
    expansions,
    *,
    source,
    excluded="",
    review="",
    references=(),
    url="",
    has_definition=False,
):
    store = {}
    for expansion in expansions:
        common.add_candidate(store, expansion, source=source, source_url=url)
    return {
        "key": key,
        "abbr_raw": key,
        "candidates": common.finalize_candidates(store),
        "excluded_reason": excluded,
        "review_reason": review,
        "type": "sigla",
        "language": "en",
        "applicability": "",
        "reference_text": "",
        "references": list(references),
        "source_url": url,
        "notes": "",
        "has_definition": has_definition,
    }


# --------------------------------------------------------------------------- #
# Utilidades comunes
# --------------------------------------------------------------------------- #


class TestCommonHelpers(unittest.TestCase):
    def test_strip_html_and_clean_text(self):
        self.assertEqual(common.strip_html("<em>(n, d)</em>"), "(n, d)")
        self.assertEqual(common.strip_html("<p>uno</p><p>dos</p>"), "uno dos")
        self.assertEqual(common.strip_html("A&nbsp;B &amp; C"), "A B & C")
        self.assertEqual(common.clean_text("  a\u00a0\u200b b  "), "a b")

    def test_normalize_expansion(self):
        self.assertEqual(
            common.normalize_expansion("Advanced Encryption Standard (algorithm)"),
            "advanced encryption standard",
        )
        self.assertEqual(
            common.normalize_expansion("Application-Programming_Interface"),
            "application programming interface",
        )
        self.assertEqual(
            common.normalize_expansion("The Random-Access Memory"),
            "random access memory",
        )
        self.assertEqual(common.normalize_expansion("(NIST) Special Publication"), "special publication")

    def test_is_valid_key(self):
        for key in ("AES", "2FA", "TCP/IP", "ASN.1", "CRC-16-CCITT"):
            self.assertTrue(common.is_valid_key(key), key)
        for key in ("A", "(n, d)", "+", "H0", "esto es largo", "a_b"):
            self.assertFalse(common.is_valid_key(key), key)
        self.assertTrue(common.is_valid_key("Wi-Fi", allow_mixed=True))
        self.assertTrue(common.is_valid_key("IaaS", allow_mixed=True))
        self.assertFalse(common.is_valid_key("IaaS"))

    def test_choose_display_prefers_clean_and_capitalized(self):
        values = [
            "application programming interface",
            "Application programming interface",
            "Application Programming Interface (API)",
            "Application Programming Interface",
        ]
        self.assertEqual(
            common.choose_display(values), "Application Programming Interface"
        )

    def test_candidates_dedupe_by_normalized(self):
        store = {}
        common.add_candidate(store, "Transport Layer Security", source="a")
        common.add_candidate(store, "Transport Layer Security (TLS)", source="b")
        common.add_candidate(store, "transport layer security", source="c")
        candidates = common.finalize_candidates(store)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["expansion"], "Transport Layer Security")
        self.assertEqual(len(candidates[0]["origins"]), 3)


# --------------------------------------------------------------------------- #
# NIST
# --------------------------------------------------------------------------- #


class TestNistAdapter(unittest.TestCase):
    def test_parse_meta_ignores_bom(self):
        meta = nist_csrc.parse_meta(
            "\ufefflastModifiedDate:2026-12-26T23:03:46.9520970-05:00\n"
            "size: 123\nzipSize: 45\nsha256: ABCD\n"
        )
        self.assertEqual(meta["sha256"], "ABCD")
        self.assertEqual(meta["lastmodifieddate"], "2026-12-26T23:03:46.9520970-05:00")
        with self.assertRaises(common.SourceFormatError):
            nist_csrc.parse_meta("size: 123\n")

    def test_check_lock_detects_changes(self):
        meta = {
            "sha256": "ABCD",
            "zipsize": "45",
            "size": "123",
            "lastmodifieddate": "2026-01-01",
        }
        raw = b"{}"
        lock = nist_csrc.build_lock(meta, raw, "2026-01-01T00:00:00+00:00", 1)
        self.assertEqual(lock["sha256"], "abcd")
        self.assertEqual(lock["json_sha256"], common.sha256_bytes(raw))
        self.assertEqual(lock["last_modified"], "2026-01-01")
        self.assertIsNone(nist_csrc.check_lock(lock, meta))
        self.assertIsNotNone(
            nist_csrc.check_lock(lock, dict(meta, sha256="FFFF"))
        )
        self.assertIsNotNone(nist_csrc.check_lock(lock, dict(meta, size="999")))

    def test_zip_member(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("folder/glossary-export.json", b'{"ok": true}')
        self.assertEqual(
            nist_csrc.zip_member_bytes(buffer.getvalue(), "glossary-export.json"),
            b'{"ok": true}',
        )
        with self.assertRaises(common.SourceFormatError):
            nist_csrc.zip_member_bytes(b"no es zip")

    def test_parse_export(self):
        raw = json.dumps(NIST_EXPORT, ensure_ascii=False).encode("utf-8-sig")
        parsed = nist_csrc.parse_export(raw)
        self.assertEqual(parsed["total_records"], 5)
        self.assertEqual(len(parsed["terms"]), 5)
        self.assertEqual(parsed["terms"][0]["term"], "AES")
        self.assertEqual(parsed["terms"][0]["definitions"][0]["text"], "A cipher.")
        entries = parsed["entries"]
        self.assertNotIn("H0", entries)

        aes = entries["AES"]
        self.assertEqual(len(aes["candidates"]), 1)
        self.assertEqual(aes["candidates"][0]["expansion"], "Advanced Encryption Standard")
        self.assertEqual(aes["references"], ["FIPS 197"])
        self.assertTrue(aes["has_definition"])
        self.assertEqual(aes["source_url"], "https://csrc.nist.gov/glossary/term/aes")

        xap = entries["XAP"]
        self.assertEqual(xap["candidates"][0]["expansion"], "XML Administration Protocol")
        self.assertEqual(xap["source_url"], "https://csrc.nist.gov/glossary/term/xap")
        self.assertEqual(xap["references"], ["NISTIR 9999"])

        self.assertEqual(len(entries["MAC"]["candidates"]), 2)
        eof = entries["EOF"]
        self.assertEqual(eof["candidates"][0]["expansion"], "End of File")
        self.assertTrue(eof["has_definition"])
        self.assertEqual(eof["references"], [])
        stats = nist_csrc.stats(entries)
        self.assertEqual(stats["total"], 4)
        self.assertEqual(stats["single"], 3)
        self.assertEqual(stats["ambiguous"], 1)

    def test_parse_export_rejects_schema_drift(self):
        bad_total = dict(NIST_EXPORT, totalRecords=99)
        with self.assertRaises(common.SourceFormatError):
            nist_csrc.parse_export(json.dumps(bad_total).encode("utf-8"))
        with self.assertRaises(common.SourceFormatError):
            nist_csrc.parse_export(b'{"totalRecords": 0}')
        with self.assertRaises(common.SourceFormatError):
            nist_csrc.parse_export(b"no es json")


# --------------------------------------------------------------------------- #
# Wikipedia
# --------------------------------------------------------------------------- #


class TestWikipediaAdapter(unittest.TestCase):
    def setUp(self):
        self.parsed = wikipedia_it.parse_wikitext(
            WIKITEXT, min_rows=1, list_url="https://en.wikipedia.org/w/index.php?oldid=1"
        )
        self.entries = self.parsed["entries"]

    def test_stats_and_unique(self):
        stats = self.parsed["stats"]
        self.assertEqual(stats["rows"], 11)
        self.assertEqual(stats["rows_used"], 11)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(stats["unique"], 10)
        self.assertEqual(stats["obsolete"], 1)
        self.assertEqual(stats["excluded"], 5)

    def test_clean_rows(self):
        ack = self.entries["ACK"]
        self.assertEqual(ack["candidates"][0]["expansion"], "Acknowledgement")
        self.assertEqual(ack["applicability"], "Transport")
        self.assertEqual(ack["reference_text"], "RFC 793")
        self.assertEqual(
            ack["source_url"],
            "https://en.wikipedia.org/wiki/Transmission_Control_Protocol",
        )
        bgp = self.entries["BGP"]
        self.assertEqual(bgp["candidates"][0]["expansion"], "Border Gateway Protocol")
        self.assertIn("routing protocol", bgp["notes"])
        radius = self.entries["RADIUS"]
        self.assertEqual(radius["review_reason"], "")
        self.assertEqual(radius["excluded_reason"], "")
        self.assertEqual(radius["source_url"], "https://en.wikipedia.org/wiki/RADIUS")

    def test_annotations_and_exclusions(self):
        ccitt = self.entries["CCITT"]
        self.assertTrue(ccitt["obsolete"])
        self.assertEqual(ccitt["excluded_reason"], "obsoleta")
        self.assertEqual(ccitt["candidates"][0]["expansion"], "Standards organization")
        self.assertEqual(self.entries["gbps"]["excluded_reason"], "unidad")
        self.assertEqual(self.entries["gbps"]["type"], "unidad")
        self.assertEqual(self.entries["CAT"]["excluded_reason"], "generico")
        self.assertEqual(self.entries["Wi-Fi"]["excluded_reason"], "no_sigla")
        self.assertEqual(self.entries["www"]["excluded_reason"], "no_sigla")
        syn = self.entries["SYN"]
        self.assertEqual(syn["key"], "SYN")
        self.assertIn("TCP", syn["notes"])
        self.assertIn("contextual", syn["review_reason"])
        self.assertIn("SYN_(TCP)", syn["source_url"])

    def test_duplicate_rows_become_ambiguous(self):
        dam = self.entries["DAM"]
        self.assertEqual(dam["rows"], 2)
        self.assertEqual(len(dam["candidates"]), 2)
        expansions = {c["expansion"] for c in dam["candidates"]}
        self.assertEqual(
            expansions, {"Database activity monitoring", "Digital asset management"}
        )
        self.assertIn("acepciones", dam["review_reason"])
        self.assertIn("DAM ref", dam["references"][0])

    def test_bad_wikitext_fails(self):
        with self.assertRaises(common.SourceFormatError):
            wikipedia_it.parse_wikitext("texto sin tabla", min_rows=1)
        with self.assertRaises(common.SourceFormatError):
            wikipedia_it.parse_wikitext(WIKITEXT, min_rows=50)
        wrong_table = WIKITEXT.replace("Abbreviation", "Abreviatura", 1).replace(
            "Meaning", "Significado", 1
        )
        with self.assertRaises(common.SourceFormatError):
            wikipedia_it.parse_wikitext(wrong_table, min_rows=1)

    def test_lock_roundtrip_and_license(self):
        lock = wikipedia_it.build_lock(
            WIKITEXT, 12345, 99, "2026-12-27T00:00:00+00:00"
        )
        self.assertEqual(lock["license"], "CC BY-SA 4.0")
        self.assertIn("oldid 12345", lock["attribution"])
        self.assertIn("oldid=12345", lock["oldid_url"])
        self.assertIsNone(wikipedia_it.check_lock(lock, 12345, WIKITEXT))
        self.assertIsNotNone(wikipedia_it.check_lock(lock, 12346, WIKITEXT))
        self.assertIsNotNone(wikipedia_it.check_lock(lock, 12345, WIKITEXT + " "))


# --------------------------------------------------------------------------- #
# Fusión
# --------------------------------------------------------------------------- #


class TestMergeIndex(unittest.TestCase):
    def _sources(self):
        nist = {
            "AES": _record(
                "AES",
                ["Advanced Encryption Standard"],
                source="nist-csrc",
                references=["FIPS 197"],
                url="https://nist/aes",
                has_definition=True,
            ),
            "MAC": _record(
                "MAC",
                ["Media Access Control", "Message Authentication Code"],
                source="nist-csrc",
                url="https://nist/mac",
            ),
            "API": _record(
                "API",
                ["Application Programming Interface"],
                source="nist-csrc",
                url="https://nist/api",
            ),
            "IA": _record(
                "IA",
                ["Information Assurance"],
                source="nist-csrc",
                url="https://nist/ia",
            ),
            "IEEE": _record(
                "IEEE",
                ["Institute of Electrical and Electronics Engineers"],
                source="nist-csrc",
                url="https://nist/ieee",
            ),
            "NISTONLY": _record(
                "NISTONLY",
                ["Something Only In Nist"],
                source="nist-csrc",
                url="https://nist/only",
            ),
            "DES": _record(
                "DES",
                ["Data Encryption Standard"],
                source="nist-csrc",
                url="https://nist/des",
            ),
            "NOEXP": _record(
                "NOEXP", [], source="nist-csrc", url="https://nist/noexp"
            ),
        }
        wiki = {
            "AES": _record(
                "AES",
                ["Advanced Encryption Standard"],
                source="wikipedia-it",
                references=["FIPS PUB 197"],
                url="https://wiki/aes",
            ),
            "MAC": _record(
                "MAC",
                ["Media access control"],
                source="wikipedia-it",
                url="https://wiki/mac",
            ),
            "API": _record(
                "API",
                ["Application Program Interface"],
                source="wikipedia-it",
                url="https://wiki/api",
            ),
            "IEEE": _record(
                "IEEE",
                ["Institute of Electrical and Electronics Engineers"],
                source="wikipedia-it",
                review="errata en la fuente",
                url="https://wiki/ieee",
            ),
            "RADIUS": _record(
                "RADIUS",
                ["Remote Authentication Dial-In User Service"],
                source="wikipedia-it",
                references=["RFC 2865"],
                url="https://wiki/radius",
            ),
            "WIKIONLY": _record(
                "WIKIONLY", ["Wiki Only Meaning"], source="wikipedia-it", url="https://wiki/only"
            ),
            "DES": _record(
                "DES",
                ["Data Encryption Standard"],
                source="wikipedia-it",
                excluded="obsoleta",
                url="https://wiki/des",
            ),
            "gbps": _record(
                "gbps",
                ["Gigabit per second"],
                source="wikipedia-it",
                excluded="unidad",
                url="https://wiki/gbps",
            ),
        }
        return {"nist-csrc": nist, "wikipedia-it": wiki}

    def _existing(self):
        return {
            "IA": {
                "expansion": "Inteligencia Artificial",
                "status": "approved",
                "type": "sigla",
                "language": "es",
                "category": "",
                "glossary": True,
                "source_url": "https://example.org/ia",
                "_layer": "global.json",
            },
            "IEEE": {
                "expansion": "Institute of Electrical and Electronics Engineers",
                "status": "approved",
                "type": "sigla",
                "language": "en",
                "category": "organismo",
                "glossary": True,
                "source_url": "https://www.ieee.org/",
                "_layer": "global.json",
            },
        }

    def test_statuses_and_conflicts(self):
        merged, revision = common.build_merged_index(self._sources(), self._existing())
        aes = merged["AES"]
        self.assertEqual(aes["status"], "approved")
        self.assertEqual(aes["confidence"], 1.0)
        self.assertEqual(aes["expansion"], "Advanced Encryption Standard")
        self.assertEqual(aes["source"], "nist-csrc+wikipedia-it")
        self.assertEqual(aes["references"], ["FIPS 197", "FIPS PUB 197"])

        self.assertEqual(merged["RADIUS"]["status"], "proposed")
        self.assertEqual(merged["RADIUS"]["confidence"], 0.9)
        self.assertEqual(merged["WIKIONLY"]["confidence"], 0.8)
        self.assertEqual(merged["NISTONLY"]["status"], "proposed")
        self.assertEqual(merged["NOEXP"]["status"], "candidate")
        self.assertEqual(merged["NOEXP"]["expansion"], "")

        mac = merged["MAC"]
        self.assertEqual(mac["status"], "ambiguous")
        self.assertEqual(len(mac["candidates"]), 2)
        self.assertIn("múltiples expansiones", mac["notes"])

        api = merged["API"]
        self.assertEqual(api["status"], "ambiguous")
        self.assertEqual(len(api["candidates"]), 2)

        ia = merged["IA"]
        self.assertEqual(ia["status"], "approved")
        self.assertEqual(ia["expansion"], "Inteligencia Artificial")
        self.assertEqual(ia["language"], "es")
        self.assertTrue(ia.get("conflicts"))

        ieee = merged["IEEE"]
        self.assertEqual(ieee["status"], "approved")
        self.assertEqual(
            ieee["expansion"], "Institute of Electrical and Electronics Engineers"
        )
        self.assertNotIn("conflicts", ieee)
        self.assertIn("errata", ieee["notes"])

        des = merged["DES"]
        self.assertEqual(des["status"], "ambiguous")
        self.assertIn("obsoleta", des["notes"])
        self.assertIn("Data Encryption Standard", des["expansion"])

        gbps = merged["gbps"]
        self.assertEqual(gbps["status"], "excluded")
        self.assertEqual(gbps["excluded_reason"], "unidad")
        self.assertFalse(gbps["glossary"])
        self.assertEqual(gbps["expansion"], "Gigabit per second")

        by_key = {}
        for row in revision:
            by_key.setdefault(row["sigla"], []).append(row)
        self.assertEqual(by_key["MAC"][0]["estado"], "ambiguous")
        self.assertEqual(by_key["API"][0]["estado"], "ambiguous")
        self.assertEqual(by_key["IA"][0]["estado"], "conflicto_global")
        self.assertEqual(by_key["DES"][0]["estado"], "ambiguous")
        self.assertNotIn("RADIUS", by_key)
        self.assertNotIn("AES", by_key)
        self.assertNotIn("gbps", by_key)

        # Las entradas locales no se modifican ni pierden su valor.
        self.assertEqual(self._existing()["IA"]["expansion"], "Inteligencia Artificial")

    def test_existing_entries_cannot_be_downgraded(self):
        sources = {
            "nist-csrc": {
                "IEEE": _record(
                    "IEEE",
                    ["Institute of Electrical and Electronics Engineers, Inc"],
                    source="nist-csrc",
                )
            }
        }
        merged, revision = common.build_merged_index(sources, self._existing())
        self.assertEqual(merged["IEEE"]["status"], "approved")
        self.assertEqual(
            merged["IEEE"]["expansion"],
            "Institute of Electrical and Electronics Engineers",
        )
        self.assertEqual(revision[0]["estado"], "conflicto_global")

    def test_load_existing_approved_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "domains").mkdir()
            (base / "global.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "IC": {"expansion": "Ingeniería Civil", "status": "approved"},
                            "NO": {"expansion": "No aprobada", "status": "proposed"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            (base / "domains" / "salud.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "IC": {"expansion": "Intervalo de confianza", "status": "approved"},
                            "OTRA": {"expansion": "Otra", "status": "approved"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            approved = common.load_existing_approved(base)
            self.assertEqual(approved["IC"]["expansion"], "Intervalo de confianza")
            self.assertEqual(approved["IC"]["_layer"], "domains/salud.json")
            self.assertIn("OTRA", approved)
            self.assertNotIn("NO", approved)

    def test_revision_csv(self):
        rows = [
            {
                "sigla": "Z",
                "estado": "ambiguous",
                "motivo": "múltiples expansiones",
                "expansion": "Zeta",
                "candidatos": "Zeta [nist-csrc] | Zzz [wikipedia-it]",
                "fuentes": "nist-csrc+wikipedia-it",
                "url": "https://example.org/z",
            },
            {
                "sigla": "A",
                "estado": "conflicto_global",
                "motivo": "conflicto con global.json",
                "expansion": "Alfa",
                "candidatos": "Alfa",
                "fuentes": "nist-csrc",
                "url": "",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "revision.csv"
            common.write_revision_csv(path, rows)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                read = list(csv.DictReader(handle))
            self.assertEqual([row["sigla"] for row in read], ["A", "Z"])
            self.assertEqual(read[1]["motivo"], "múltiples expansiones")


# --------------------------------------------------------------------------- #
# Integración del script
# --------------------------------------------------------------------------- #


class TestImporterMerge(unittest.TestCase):
    def test_merge_outputs_writes_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "nist").mkdir()
            (base / "wiki").mkdir()
            (base / "sources").mkdir()
            (base / "global.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "IA": {
                                "expansion": "Inteligencia Artificial",
                                "status": "approved",
                                "language": "es",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            (base / "sources" / "wikipedia-it.lock.json").write_text(
                json.dumps({"revid": 1, "license": "CC BY-SA 4.0"}),
                encoding="utf-8",
            )
            (base / "domains").mkdir()
            (base / "domains" / "nist-csrc.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "AES": {
                                "expansion": "Dominio no debe realimentar el índice",
                                "status": "approved",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            (base / "nist" / "acronyms.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "AES": _record(
                                "AES",
                                ["Advanced Encryption Standard"],
                                source="nist-csrc",
                            )
                        }
                    }
                ),
                encoding="utf-8",
            )
            (base / "wiki" / "initialisms.json").write_text(
                json.dumps(
                    {
                        "entries": {
                            "RADIUS": _record(
                                "RADIUS",
                                ["Remote Authentication Dial-In User Service"],
                                source="wikipedia-it",
                            )
                        }
                    }
                ),
                encoding="utf-8",
            )
            info = importer.merge_outputs(base, "2026-12-27T00:00:00+00:00")
            self.assertEqual(info["total"], 3)
            self.assertEqual(info["counts"], {"approved": 1, "proposed": 2})
            index = json.loads(
                (base / "external" / "acronyms_index.json").read_text(encoding="utf-8")
            )
            self.assertEqual(index["entries"]["AES"]["status"], "proposed")
            self.assertEqual(index["entries"]["AES"]["expansion"], "Advanced Encryption Standard")
            self.assertEqual(index["entries"]["IA"]["status"], "approved")
            self.assertIn("wikipedia-it", index["sources"])
            self.assertTrue((base / "external" / "revision.csv").is_file())


# --------------------------------------------------------------------------- #
# Invariantes sobre los artefactos generados (si existen en el repo)
# --------------------------------------------------------------------------- #


class TestGeneratedArtifacts(unittest.TestCase):
    def setUp(self):
        self.base = ROOT / "acronyms"
        self.index_path = self.base / "external" / "acronyms_index.json"
        if not self.index_path.is_file():
            self.skipTest("Aún no se generó acronyms/external/acronyms_index.json")

    def test_index_invariants(self):
        index = json.loads(self.index_path.read_text(encoding="utf-8"))
        entries = index["entries"]
        self.assertGreater(len(entries), 100)
        for key, entry in entries.items():
            self.assertEqual(entry["acronym"], key)
            if entry["status"] == "approved":
                self.assertTrue(entry["expansion"])
                self.assertEqual(entry["confidence"], 1.0)
                self.assertNotIn("<", entry["expansion"])
                self.assertNotIn(">", entry["expansion"])
            if entry["status"] == "ambiguous":
                self.assertGreaterEqual(len(entry.get("candidates", [])), 1)

    def test_global_approved_preserved(self):
        global_entries = json.loads(
            (self.base / "global.json").read_text(encoding="utf-8")
        )["entries"]
        index = json.loads(self.index_path.read_text(encoding="utf-8"))["entries"]
        for key, entry in global_entries.items():
            if entry.get("status") != "approved":
                continue
            self.assertIn(key, index)
            self.assertEqual(index[key]["status"], "approved")
            self.assertEqual(index[key]["expansion"], entry["expansion"])

    def test_locks_and_attribution(self):
        nist_lock = json.loads(
            (self.base / "sources" / "nist-csrc.lock.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(nist_lock["sha256"]), 64)
        self.assertTrue(nist_lock["last_modified"])
        self.assertEqual(nist_lock["total_records"], nist_lock["total_records"])
        wiki = json.loads(
            (self.base / "wiki" / "initialisms.json").read_text(encoding="utf-8")
        )
        self.assertEqual(wiki["license"], "CC BY-SA 4.0")
        self.assertIn("Wikipedia contributors", wiki["attribution"])
        self.assertIn("oldid", wiki["attribution"])


if __name__ == "__main__":
    unittest.main()
