"""Pruebas de la Fase 4: refresco seguro, diffs y verificación continua."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import refresh_acronym_sources as refresh  # noqa: E402
from acronym_sources import common, nist_csrc, wikipedia_it  # noqa: E402

FETCHED_AT = "2026-12-27T00:00:00+00:00"


def _nist_export() -> dict:
    return {
        "totalRecords": 3,
        "parentTerms": [
            {
                "term": "ACK",
                "link": "https://csrc.nist.gov/glossary/term/ack",
                "abbrSyn": ["Acknowledgement"],
                "definitions": [],
            },
            {
                "term": "TLS",
                "link": "https://csrc.nist.gov/glossary/term/tls",
                "abbrSyn": ["Transport Layer Security"],
                "definitions": [
                    {
                        "text": "A security protocol that provides privacy and data integrity between two communicating applications.",
                        "sources": [
                            {
                                "text": "NIST SP 800-52 Rev. 2",
                                "link": "https://doi.org/10.6028/NIST.SP.800-52r2",
                                "underTerm": "Transport Layer Security (TLS)",
                            }
                        ],
                    }
                ],
            },
            {
                "term": "SAMPLE",
                "link": "https://csrc.nist.gov/glossary/term/sample",
                "abbrSyn": ["Sample Protocol"],
                "definitions": [],
            },
        ],
    }


def _wikitext(extra_rows: list[tuple[str, str, str]] | None = None) -> str:
    rows: list[tuple[str, str, str, str]] = [
        (
            "ACK",
            "[[Transmission Control Protocol|ACK]]",
            "Acknowledgement",
            "RFC 793",
        ),
        (
            "TLS",
            "[[Transport Layer Security|TLS]]",
            "Transport Layer Security",
            "RFC 8446",
        ),
        (
            "RADIUS",
            "[[RADIUS]]",
            "Remote Authentication Dial-In User Service",
            "RFC 2865",
        ),
    ]
    for index in range(97):
        key = "TF%03d" % index
        rows.append(
            (
                key,
                key,
                "Filler thing number %d" % index,
                "RFC 9000",
            )
        )
    for key, link_cell, meaning, reference in extra_rows or []:
        rows.append((key, link_cell, meaning, reference))

    lines = [
        '{| class="wikitable sortable" border="1"',
        "|-",
        '! scope="col" | Abbreviation',
        '! scope="col" | Meaning',
        '! scope="col" | Primary Applicability',
        '! scope="col" | Normative Reference',
    ]
    for _key, link_cell, meaning, reference in rows:
        lines.extend(
            [
                "|-",
                "| %s" % link_cell,
                "| %s" % meaning,
                "| Test",
                "| %s" % reference,
            ]
        )
    lines.append("|}")
    return "\n".join(lines) + "\n"


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _prepare_repo(base: Path, wikitext: str, *, revid: int = 100) -> None:
    """Crea caché, locks, global y editorial mínimos para probar --offline."""
    raw_nist = json.dumps(_nist_export(), ensure_ascii=False).encode("utf-8-sig")
    meta_text = (
        "lastModifiedDate:2026-12-27T00:00:00.0000000-05:00\n"
        "size:%d\nzipSize:%d\nsha256:%s\n"
        % (len(raw_nist), len(raw_nist), common.sha256_bytes(raw_nist))
    )
    nist_cache = base / "sources" / "raw" / nist_csrc.SOURCE
    nist_cache.mkdir(parents=True, exist_ok=True)
    (nist_cache / nist_csrc.ZIP_MEMBER).write_bytes(raw_nist)
    (nist_cache / "glossary-export.meta").write_text(meta_text, encoding="utf-8")
    meta = nist_csrc.parse_meta(meta_text)
    _write_json(
        base / nist_csrc.LOCK_REL,
        nist_csrc.build_lock(meta, raw_nist, FETCHED_AT, 3),
    )

    wiki_cache = base / "sources" / "raw" / wikipedia_it.SOURCE
    wiki_cache.mkdir(parents=True, exist_ok=True)
    (wiki_cache / "wikitext.txt").write_text(wikitext, encoding="utf-8")
    _write_json(
        wiki_cache / "meta.json",
        {
            "title": wikipedia_it.PAGE_TITLE,
            "pageid": 1,
            "revid": revid,
            "wikitext_sha256": common.sha256_text(wikitext),
            "fetched_at": FETCHED_AT,
        },
    )
    _write_json(
        base / wikipedia_it.LOCK_REL,
        wikipedia_it.build_lock(wikitext, revid, 1, FETCHED_AT),
    )

    _write_json(
        base / "global.json", {"entries": {}}
    )
    _write_json(
        base / "curation" / "informatica_editorial.json",
        {
            "schema": 1,
            "reviewed_at": "2026-12-27",
            "reviewed_by": "test",
            "allow": {"SAMPLE": "Sample Protocol"},
            "resolve": {},
            "deny": [],
        },
    )


class TestDiff(unittest.TestCase):
    def test_diff_entries_index_and_domain(self):
        old = {
            "A": {"status": "proposed", "expansion": "Alfa", "source": "nist-csrc"},
            "B": {"status": "approved", "expansion": "Beta", "source": "a+b"},
        }
        new = {
            "A": {"status": "ambiguous", "expansion": "Alfa", "source": "nist-csrc"},
            "C": {"status": "proposed", "expansion": "Gamma", "source": "wikipedia-it"},
        }
        diff = refresh.diff_entries(old, new, refresh.INDEX_FIELDS, kind="index")
        self.assertEqual([x["acronym"] for x in diff["added"]], ["C"])
        self.assertEqual([x["acronym"] for x in diff["removed"]], ["B"])
        self.assertEqual(diff["changed"][0]["acronym"], "A")
        self.assertEqual(
            diff["changed"][0]["changes"]["status"],
            {"old": "proposed", "new": "ambiguous"},
        )
        self.assertEqual(
            diff["counts"], {"added": 1, "removed": 1, "changed": 1}
        )

        old_domain = {
            "TLS": {
                "expansion": "Transport Layer Security",
                "status": "approved",
                "curation_tier": "curaduria_allow",
                "source": "nist-csrc",
                "definition": {"text": "Old definition", "sources": [{"text": "A"}]},
            }
        }
        new_domain = {
            "TLS": {
                "expansion": "Transport Layer Security",
                "status": "approved",
                "curation_tier": "curaduria_allow",
                "source": "nist-csrc",
                "definition": {"text": "New definition", "sources": [{"text": "B"}]},
            }
        }
        diff_domain = refresh.diff_entries(
            old_domain, new_domain, refresh.DOMAIN_FIELDS, kind="domain"
        )
        changes = diff_domain["changed"][0]["changes"]
        self.assertEqual(changes["definition"]["new"], "New definition")
        self.assertEqual(changes["definition_sources"]["new"], "B")

    def test_render_report_text(self):
        text = refresh.render_report_text(
            {
                "schema": 1,
                "checked_at": "2026-12-27T00:00:00+00:00",
                "status": "updated",
                "sources": {
                    "nist-csrc": {
                        "changed": True,
                        "old_sha256": "a" * 64,
                        "new_sha256": "b" * 64,
                        "detail": "cambió",
                    },
                    "wikipedia-it": {"changed": False, "old_revid": 1, "new_revid": 1},
                },
                "index": {
                    "old_count": 10,
                    "new_count": 11,
                    "counts": {"added": 1, "removed": 0, "changed": 0},
                    "added": [
                        {"acronym": "NEW", "status": "proposed", "expansion": "New Thing"}
                    ],
                },
                "domain": {
                    "old_count": 5,
                    "new_count": 5,
                    "counts": {"added": 0, "removed": 0, "changed": 0},
                    "added": [],
                    "removed": [],
                    "changed": [],
                },
                "definitions": 4,
                "review_pending": 2,
                "new_unapproved_keys": [{"acronym": "NEW"}],
            }
        )
        self.assertIn("Estado: updated", text)
        self.assertIn("nist-csrc: CAMBIÓ", text)
        self.assertIn("Altas en índice externo (1)", text)
        self.assertIn("+ NEW [proposed] New Thing", text)
        error_text = refresh.render_report_text(
            {"checked_at": "x", "status": "error", "error": "fallo"}
        )
        self.assertIn("Error: fallo", error_text)


class TestUpstreamAndLocalChecks(unittest.TestCase):
    def test_load_existing_approved_can_ignore_domains(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_json(
                base / "global.json",
                {"entries": {"G": {"status": "approved", "expansion": "Global"}}},
            )
            _write_json(
                base / "domains" / "d.json",
                {"entries": {"D": {"status": "approved", "expansion": "Domain"}}},
            )
            only_global = common.load_existing_approved(base, include_domains=False)
            self.assertEqual(set(only_global), {"G"})
            with_domains = common.load_existing_approved(base)
            self.assertEqual(set(with_domains), {"G", "D"})

    def test_check_upstream_detects_nist_and_wikipedia_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            nist_lock = {
                "source": "nist-csrc",
                "sha256": "a" * 64,
                "zip_size": 10,
                "json_size": 20,
                "last_modified": "2026-12-27T00:00:00",
            }
            wiki_lock = {"source": "wikipedia-it", "revid": 100}
            _write_json(base / nist_csrc.LOCK_REL, nist_lock)
            _write_json(base / wikipedia_it.LOCK_REL, wiki_lock)
            meta_ok = (
                "lastModifiedDate:2026-12-27T00:00:00\nsize:20\nzipSize:10\n"
                "sha256:%s\n" % ("a" * 64)
            )
            with mock.patch.object(
                refresh.common, "http_get", return_value=meta_ok.encode("utf-8")
            ), mock.patch.object(wikipedia_it, "fetch_current_revid", return_value=100):
                result = refresh.check_upstream(base)
            self.assertFalse(result["changed"])
            self.assertFalse(result["sources"]["nist-csrc"]["changed"])

            meta_changed = meta_ok.replace("a" * 64, "b" * 64)
            with mock.patch.object(
                refresh.common, "http_get", return_value=meta_changed.encode("utf-8")
            ), mock.patch.object(wikipedia_it, "fetch_current_revid", return_value=101):
                result = refresh.check_upstream(base)
            self.assertTrue(result["changed"])
            self.assertTrue(result["sources"]["nist-csrc"]["changed"])
            self.assertTrue(result["sources"]["wikipedia-it"]["changed"])
            self.assertIn("101", result["sources"]["wikipedia-it"]["detail"])

    def test_check_upstream_reports_network_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_json(base / nist_csrc.LOCK_REL, {"sha256": "a" * 64})
            _write_json(base / wikipedia_it.LOCK_REL, {"revid": 1})
            with mock.patch.object(
                refresh.common,
                "http_get",
                side_effect=common.SourceError("sin red"),
            ), mock.patch.object(
                wikipedia_it, "fetch_current_revid", side_effect=common.SourceError("sin red")
            ):
                result = refresh.check_upstream(base)
            self.assertTrue(result["sources"]["nist-csrc"].get("error"))
            self.assertTrue(result["sources"]["wikipedia-it"].get("error"))


class TestWikipediaRevid(unittest.TestCase):
    def test_fetch_current_revid_parses_and_validates(self):
        ok_payload = json.dumps(
            {"parse": {"title": wikipedia_it.PAGE_TITLE, "revid": 123}}
        ).encode("utf-8")
        with mock.patch.object(wikipedia_it, "http_get", return_value=ok_payload):
            self.assertEqual(wikipedia_it.fetch_current_revid(), 123)
        bad_revid = b'{"parse": {"title": "List of information technology initialisms", "revid": 0}}'
        with mock.patch.object(wikipedia_it, "http_get", return_value=bad_revid):
            with self.assertRaises(common.SourceFormatError):
                wikipedia_it.fetch_current_revid()
        wrong_title = b'{"parse": {"title": "Otra p\xc3\xa1gina", "revid": 5}}'
        with mock.patch.object(wikipedia_it, "http_get", return_value=wrong_title):
            with self.assertRaises(common.SourceFormatError):
                wikipedia_it.fetch_current_revid()


class TestRefreshOfflineFlow(unittest.TestCase):
    def test_offline_refresh_diff_and_editorial_error_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _prepare_repo(base, _wikitext())

            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--force"]), 0
            )
            domain = json.loads(
                (base / "domains" / "nist-csrc.json").read_text(encoding="utf-8")
            )
            self.assertEqual(domain["count"], 101)
            self.assertEqual(
                set(domain["entries"]) & {"ACK", "TLS", "RADIUS", "SAMPLE"},
                {"ACK", "TLS", "RADIUS", "SAMPLE"},
            )
            self.assertEqual(
                domain["entries"]["SAMPLE"]["curation_tier"], "curaduria_allow"
            )
            self.assertEqual(domain["entries"]["TLS"]["curation_tier"], "acuerdo_fuentes")
            self.assertIn("definition", domain["entries"]["TLS"])
            report = json.loads(
                (base / "external" / "refresh_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["status"], "updated")
            self.assertEqual(report["domain"]["counts"]["added"], 101)
            self.assertEqual(report["index"]["new_count"], 101)
            self.assertTrue((base / "external" / "refresh_report.txt").is_file())
            self.assertEqual(refresh.main(["--acronyms-dir", str(base), "--offline", "--check"]), 0)

            # Nuevo refresco: dos claves nuevas (una con referencia y otra sin ella).
            new_wikitext = _wikitext(
                [
                    ("NEWW", "NEWW", "New Wiki Widget", "RFC 9999"),
                    ("NONEW", "NONEW", "No Reference Thing", ""),
                ]
            )
            (base / "sources" / "raw" / wikipedia_it.SOURCE / "wikitext.txt").write_text(
                new_wikitext, encoding="utf-8"
            )
            _write_json(
                base / "sources" / "raw" / wikipedia_it.SOURCE / "meta.json",
                {
                    "title": wikipedia_it.PAGE_TITLE,
                    "pageid": 1,
                    "revid": 101,
                    "wikitext_sha256": common.sha256_text(new_wikitext),
                    "fetched_at": FETCHED_AT,
                },
            )
            _write_json(
                base / wikipedia_it.LOCK_REL,
                wikipedia_it.build_lock(new_wikitext, 101, 1, FETCHED_AT),
            )
            # Con lock nuevo y artefactos viejos, --check debe detectar inconsistencia.
            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--check"]), 1
            )
            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--force"]), 0
            )
            domain = json.loads(
                (base / "domains" / "nist-csrc.json").read_text(encoding="utf-8")
            )
            self.assertEqual(domain["count"], 102)
            self.assertIn("NEWW", domain["entries"])
            self.assertNotIn("NONEW", domain["entries"])
            report = json.loads(
                (base / "external" / "refresh_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["status"], "updated")
            self.assertEqual(report["index"]["counts"]["added"], 2)
            self.assertEqual(
                [item["acronym"] for item in report["domain"]["added"]], ["NEWW"]
            )
            self.assertEqual(
                {item["acronym"] for item in report["new_unapproved_keys"]},
                {"NEWW", "NONEW"},
            )

            # Un editorial inválido no debe pisar el dominio existente.
            domain_before = (base / "domains" / "nist-csrc.json").read_bytes()
            editorial_path = base / "curation" / "informatica_editorial.json"
            editorial = json.loads(editorial_path.read_text(encoding="utf-8"))
            editorial["allow"]["SAMPLE"] = "Expansión Equivocada"
            _write_json(editorial_path, editorial)
            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--force"]), 1
            )
            self.assertEqual(
                (base / "domains" / "nist-csrc.json").read_bytes(), domain_before
            )
            error_report = json.loads(
                (base / "external" / "refresh_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(error_report["status"], "error")
            self.assertIn("SAMPLE", error_report["error"])

    def test_no_upstream_change_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(
                refresh,
                "check_upstream",
                return_value={"changed": False, "sources": {}},
            ):
                self.assertEqual(refresh.main(["--acronyms-dir", str(base)]), 0)
            self.assertEqual(list(base.iterdir()), [])

    def test_check_returns_three_when_upstream_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _prepare_repo(base, _wikitext())
            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--force"]), 0
            )
            with mock.patch.object(
                refresh,
                "check_upstream",
                return_value={"changed": True, "sources": {}},
            ):
                self.assertEqual(refresh.main(["--acronyms-dir", str(base), "--check"]), 3)

    def test_bad_local_state_check_returns_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(
                refresh.main(["--acronyms-dir", str(base), "--offline", "--check"]), 1
            )


if __name__ == "__main__":
    unittest.main()
