"""Pruebas de la lógica pura extraída de la UI (sin Streamlit)."""

from __future__ import annotations

import csv
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from audit_view import (
    AUDIT_ONIX_FIELDS,
    build_audit_onix_manual,
    build_audit_report_view,
    build_fix_payload,
    build_fix_result_view,
    build_manual_review_export,
    build_manual_review_rows,
    build_metadata_fix_view,
    manual_review_to_csv,
    summarize_manual_review,
)
from epub_audit_report import audit_checklist_to_csv, audit_report_to_markdown
from epub_audit_service import resolve_audit_target
from epub_metadata_fix import CONFORMS_TO_VALUE
from pdf_epub_view import (
    build_batch_zip,
    build_direct_metadata,
    build_onix_manual,
    build_pdf_to_epub_options,
    initial_legal_page,
    legal_preview_rows,
    legal_source_label,
    math_inventory_caption,
    preflight_detail,
)
from pdf_epub_service import PdfToEpubOptions


class TestAuditView(unittest.TestCase):
    def _report(self, *, status="errors"):
        return {
            "status": status,
            "container": {"version": "3.0", "encrypted": False},
            "input": {"name": "libro.epub"},
            "summary": {"blockers": 1, "errors": 2, "warnings": 3},
            "inventory": {
                "content": {"documents": 4, "images": 5},
                "metadata": {"title": "Título", "language": "es"},
                "package": {"layout": "reflowable"},
                "claims": {"accessibilityFeature": ["alternativeText"]},
            },
            "limitations": ["Limitación de prueba"],
            "checklist": [
                {"id": "toc", "label": "Índice", "status": "presente", "detail": "ok"}
            ],
            "findings": [
                {
                    "severity": "error",
                    "code": "IMG_ALT_MISSING",
                    "criterion": "WCAG 1.1.1",
                    "file": "",
                    "source": "validator",
                    "message": "Imagen sin alt",
                    "fix_hint": "Añadir alt",
                },
                {
                    "severity": "warning",
                    "code": "ARIA_ROLE",
                    "criterion": "ARIA",
                    "file": "a.xhtml",
                    "source": "audit",
                    "message": "Rol raro",
                    "fix_hint": "",
                },
            ],
            "manual_checks": [
                {"label": "Contraste", "criterion": "WCAG 1.4.3", "note": "Manual"}
            ],
            "epubcheck": {
                "available": True,
                "ok": False,
                "returncode": 3,
                "output": "errores",
            },
            "ace": {
                "available": True,
                "returncode": 1,
                "version": "1.4.6",
                "counts": {
                    "total": 1,
                    "critical": 0,
                    "serious": 1,
                    "moderate": 0,
                    "minor": 0,
                },
                "violations": [
                    {
                        "rule": "image-alt",
                        "impact": "serious",
                        "file": "a.xhtml",
                        "description": "falta alt",
                        "selector": "img",
                        "help_url": "https://example.test",
                    }
                ],
                "output": "salida ace",
            },
        }

    def test_view_builds_metrics_status_and_rows(self):
        view = build_audit_report_view(self._report())
        self.assertEqual(view["metrics"]["version"], "3.0")
        self.assertEqual(view["metrics"]["documents"], 4)
        self.assertEqual(view["metrics"]["images"], 5)
        self.assertEqual(view["metrics"]["errors"], 3)
        self.assertEqual(view["metrics"]["warnings"], 3)
        self.assertEqual(view["status_kind"], "error")
        self.assertIn("1 bloqueante(s) y 2 error(es)", view["status_message"])
        self.assertIn("Título: Título", view["caption"])
        self.assertEqual(view["limitations"], ["Limitación de prueba"])
        self.assertEqual(view["checklist_rows"][0]["Capacidad"], "Índice")
        self.assertEqual(view["manual_check_rows"][0]["Comprobación"], "Contraste")
        self.assertEqual(len(view["finding_rows"]), 2)
        self.assertEqual(view["finding_rows"][0]["Archivo"], "—")
        self.assertEqual(view["epubcheck"]["level"], "warning")
        self.assertIn("código 3", view["epubcheck"]["message"])
        self.assertEqual(view["ace"]["level"], "warning")
        self.assertIn("image-alt", view["ace"]["violation_rows"][0]["Regla"])
        self.assertEqual(view["stem"], "libro.epub")

    def test_view_filters_findings_by_severity(self):
        view = build_audit_report_view(self._report(), severity="warning")
        self.assertEqual(len(view["finding_rows"]), 1)
        self.assertEqual(view["finding_rows"][0]["Código"], "ARIA_ROLE")

    def test_view_handles_success_messages(self):
        view = build_audit_report_view(
            {"status": "ok", "inventory": {}, "summary": {}}
        )
        self.assertEqual(view["status_kind"], "success")
        self.assertIn("no encontró errores", view["status_message"])
        self.assertIsNone(view["epubcheck"])
        self.assertIsNone(view["ace"])


class TestMetadataFixView(unittest.TestCase):
    def _proposal_data(self):
        return {
            "blocked": False,
            "input": {"name": "libro.epub"},
            "metadata": {
                "title": "",
                "language": "",
                "identifier": "",
                "modified": "",
                "creators": [],
                "publisher": "",
            },
            "proposals": [
                {
                    "key": "dc:title",
                    "field": "dc:title",
                    "value": "Capítulo 1",
                    "auto": True,
                    "origin": "derived_content",
                    "note": "Título ausente.",
                    "finding_code": "MISSING_TITLE",
                    "candidates": [
                        {"value": "Capítulo 1"},
                        {"value": "Otra opción"},
                    ],
                },
                {
                    "key": "schema:accessibilityFeature",
                    "field": "schema:accessibilityFeature",
                    "value": ["alternativeText", "readingOrder"],
                    "auto": True,
                    "origin": "derived_evidence",
                    "note": "Respaldadas por el contenido.",
                    "finding_code": "MISSING_ACCESSIBILITY_FEATURE",
                },
                {
                    "key": "dcterms:conformsTo",
                    "field": "dcterms:conformsTo",
                    "value": CONFORMS_TO_VALUE,
                    "auto": False,
                    "origin": "derived_evidence",
                    "note": "Requiere revisión manual.",
                    "finding_code": "MISSING_CONFORMANCE",
                },
                {
                    "key": "schema:accessibilityHazard",
                    "field": "schema:accessibilityHazard",
                    "value": "none",
                    "auto": False,
                    "origin": "derived_evidence",
                    "note": "Confirma el peligro.",
                    "finding_code": "ACCESSIBILITY_HAZARD",
                    "options": ["none", "unknown"],
                },
            ],
            "pending": [
                {
                    "kind": "missing_evidence",
                    "key": "dc:language",
                    "field": "dc:language",
                    "finding_code": "MISSING_LANGUAGE",
                    "message": "No se pudo deducir el idioma.",
                    "options": ["user_value"],
                },
                {
                    "kind": "conflict",
                    "key": "conflict:CLAIM_MATHML_MISMATCH",
                    "field": "schema:accessibilityFeature",
                    "finding_code": "CLAIM_MATHML_MISMATCH",
                    "message": "Declara MathML pero no hay.",
                    "options": ["remove_claim", "keep"],
                },
            ],
        }

    def test_view_builds_fields_confirmation_and_pending(self):
        view = build_metadata_fix_view(self._proposal_data())
        self.assertFalse(view["blocked"])
        self.assertTrue(view["has_form"])
        fields = {item["key"]: item for item in view["fields"]}
        self.assertEqual(fields["dc:title"]["kind"], "text")
        self.assertEqual(fields["dc:title"]["candidates"], ["Capítulo 1", "Otra opción"])
        self.assertEqual(fields["schema:accessibilityFeature"]["kind"], "multiselect")
        self.assertEqual(
            fields["schema:accessibilityFeature"]["value"],
            ["alternativeText", "readingOrder"],
        )
        self.assertTrue(fields["dcterms:conformsTo"]["requires_confirmation"])
        self.assertFalse(fields["dcterms:conformsTo"]["auto"])
        self.assertEqual(fields["schema:accessibilityHazard"]["kind"], "select")
        self.assertIn("unknown", fields["schema:accessibilityHazard"]["options"])
        self.assertTrue(fields["dc:language"]["pending_missing_evidence"])
        self.assertEqual(fields["dc:language"]["value"], "")
        self.assertEqual(len(view["pending"]), 1)
        self.assertEqual(
            view["pending"][0]["finding_code"], "CLAIM_MATHML_MISMATCH"
        )
        self.assertEqual(len(view["optional_fields"]), 5)
        existing = {row["Campo"]: row["Valor actual"] for row in view["existing_rows"]}
        self.assertEqual(existing["Título"], "—")

    def test_view_blocked_has_no_form(self):
        view = build_metadata_fix_view({"blocked": True, "reason": "DRM"})
        self.assertTrue(view["blocked"])
        self.assertEqual(view["reason"], "DRM")
        self.assertEqual(view["fields"], [])
        self.assertFalse(view["has_form"])

    def test_payload_only_sends_confirmed_or_edited_values(self):
        view = build_metadata_fix_view(self._proposal_data())
        unchanged_values = {
            "dc:title": "Capítulo 1",
            "schema:accessibilityFeature": ["alternativeText", "readingOrder"],
            "dcterms:conformsTo": CONFORMS_TO_VALUE,
            "schema:accessibilityHazard": "none",
            "dc:language": "",
        }
        payload = build_fix_payload(view["fields"], unchanged_values)
        self.assertEqual(
            payload, {"overrides": {}, "confirmed": [], "replace_fields": []}
        )

        payload = build_fix_payload(
            view["fields"],
            unchanged_values,
            confirmed_keys={"dcterms:conformsTo"},
        )
        self.assertEqual(payload["confirmed"], ["dcterms:conformsTo"])
        self.assertEqual(payload["overrides"], {})

        edited = dict(unchanged_values)
        edited["dc:title"] = "Título nuevo"
        edited["dc:language"] = "en"
        edited["schema:accessibilityFeature"] = ["alternativeText"]
        payload = build_fix_payload(
            view["fields"],
            edited,
            confirmed_keys={"dcterms:conformsTo", "schema:accessibilityHazard"},
            optional_values={
                "dc:creator": "Autora Uno\n\nAutor Dos\n",
                "dc:publisher": " Editorial ",
                "dc:description": "   ",
            },
        )
        self.assertEqual(payload["overrides"]["dc:title"], "Título nuevo")
        self.assertEqual(payload["overrides"]["dc:language"], "en")
        self.assertEqual(
            payload["overrides"]["schema:accessibilityFeature"], ["alternativeText"]
        )
        self.assertEqual(payload["overrides"]["dc:creator"], ["Autora Uno", "Autor Dos"])
        self.assertEqual(payload["overrides"]["dc:publisher"], "Editorial")
        self.assertNotIn("dc:description", payload["overrides"])
        self.assertNotIn("dcterms:conformsTo", payload["overrides"])
        self.assertEqual(
            payload["confirmed"], ["dcterms:conformsTo", "schema:accessibilityHazard"]
        )

        # Un campo no confirmado no se envía aunque el valor visible cambie.
        hazard_edited = dict(unchanged_values)
        hazard_edited["schema:accessibilityHazard"] = "unknown"
        payload = build_fix_payload(view["fields"], hazard_edited)
        self.assertNotIn("schema:accessibilityHazard", payload["overrides"])
        self.assertEqual(payload["confirmed"], [])

    def test_edit_existing_fields_and_replace_payload(self):
        proposal_data = {
            "blocked": False,
            "input": {"name": "libro.epub"},
            "metadata": {
                "title": "Título actual",
                "language": "es",
                "identifier": "urn:uuid:11111111-1111-1111-1111-111111111111",
                "modified": "2026-01-01T00:00:00Z",
                "creators": ["Autora Uno", "Autor Dos"],
                "publisher": "Editorial actual",
                "date": "2020",
                "description": "Descripción actual",
                "rights": "Derechos actuales",
            },
            "claims": {
                "access_modes": ["textual", "visual"],
                "access_mode_sufficient": ["textual"],
                "accessibility_features": ["readingOrder", "alternativeText"],
                "hazards": ["none"],
                "summary": "Resumen actual.",
                "conforms_to": [CONFORMS_TO_VALUE],
                "page_break_source": "none",
            },
            "proposals": [],
            "pending": [],
        }
        view_off = build_metadata_fix_view(proposal_data)
        self.assertEqual(view_off["fields"], [])
        self.assertEqual(view_off["optional_fields"], [])

        view_on = build_metadata_fix_view(proposal_data, edit_existing=True)
        fields = {item["key"]: item for item in view_on["fields"]}
        self.assertIn("dc:title", fields)
        self.assertEqual(fields["dc:creator"]["kind"], "lines")
        self.assertEqual(fields["dc:creator"]["value"], ["Autora Uno", "Autor Dos"])
        self.assertEqual(fields["schema:accessibilityFeature"]["kind"], "multiselect")
        self.assertEqual(
            fields["schema:accessibilityFeature"]["value"],
            ["readingOrder", "alternativeText"],
        )
        self.assertEqual(fields["schema:accessibilityHazard"]["kind"], "multiselect")
        self.assertTrue(fields["dc:title"]["is_existing"])
        self.assertFalse(fields["dc:title"]["requires_confirmation"])
        self.assertEqual(view_on["optional_fields"], [])

        # Valores sin tocar: no se envía nada.
        unchanged = {item["key"]: item["value"] for item in view_on["fields"]}
        payload = build_fix_payload(view_on["fields"], unchanged)
        self.assertEqual(
            payload, {"overrides": {}, "confirmed": [], "replace_fields": []}
        )

        changed = dict(unchanged)
        changed["dc:title"] = "Título nuevo"
        changed["dc:creator"] = "Autora Uno\nAutor Tres\n"
        changed["schema:accessibilityFeature"] = ["readingOrder"]
        payload = build_fix_payload(view_on["fields"], changed)
        self.assertEqual(payload["overrides"]["dc:title"], "Título nuevo")
        self.assertEqual(payload["overrides"]["dc:creator"], ["Autora Uno", "Autor Tres"])
        self.assertEqual(
            payload["overrides"]["schema:accessibilityFeature"], ["readingOrder"]
        )
        self.assertEqual(
            payload["replace_fields"],
            ["dc:creator", "dc:title", "schema:accessibilityFeature"],
        )
        self.assertEqual(payload["confirmed"], [])

    def test_optional_fields_hidden_when_value_already_exists(self):
        proposal_data = {
            "blocked": False,
            "metadata": {
                "title": "Título",
                "language": "es",
                "identifier": "urn:uuid:11111111-1111-1111-1111-111111111111",
                "publisher": "Editorial existente",
                "creators": ["Autora"],
            },
            "claims": {},
            "proposals": [],
            "pending": [],
        }
        view = build_metadata_fix_view(proposal_data)
        optional_keys = {item["key"] for item in view["optional_fields"]}
        self.assertNotIn("dc:creator", optional_keys)
        self.assertNotIn("dc:publisher", optional_keys)
        self.assertIn("dc:date", optional_keys)
        self.assertIn("dc:description", optional_keys)
        self.assertIn("dc:rights", optional_keys)

    def test_existing_image_alt_payload_and_diff_descriptor(self):
        proposal_data = {
            "blocked": False,
            "input": {"name": "libro.epub"},
            "metadata": {},
            "proposals": [
                {
                    "key": "content:lang:chap1.xhtml",
                    "category": "content",
                    "content_kind": "html_lang",
                    "label": "Idioma de <html> — chap1.xhtml",
                    "value": 'lang="es" xml:lang="es"',
                    "description": 'Añadir lang="es".',
                    "preview_diff": "--- antes\n+++ después\n+lang=\"es\"",
                    "auto": False,
                    "requires_confirmation": True,
                    "origin": "derived_content",
                    "finding_code": "LANGUAGE_TAGGING",
                    "note": "Declara el idioma.",
                },
                {
                    "key": "content:img_alt:chap1.xhtml:1",
                    "category": "content",
                    "content_kind": "image_alt",
                    "label": "Editar texto alternativo de «img.png» — chap1.xhtml",
                    "value": "Figura original",
                    "current_value": "Figura original",
                    "is_existing": True,
                    "auto": False,
                    "requires_confirmation": False,
                    "editable_value": True,
                    "origin": "manual",
                    "finding_code": "IMG_ALT_EDIT",
                    "note": "Cambia el alt o marca decorativa.",
                },
            ],
            "pending": [],
        }
        view = build_metadata_fix_view(proposal_data)
        fields = {item["key"]: item for item in view["fields"]}
        self.assertIn("+lang", fields["content:lang:chap1.xhtml"]["preview_diff"])
        alt = fields["content:img_alt:chap1.xhtml:1"]
        self.assertEqual(alt["kind"], "image_alt")
        self.assertEqual(alt["value"], "Figura original")
        self.assertTrue(alt["is_existing"])

        values = {
            "content:lang:chap1.xhtml": 'lang="es" xml:lang="es"',
            "content:img_alt:chap1.xhtml:1": "Figura original",
        }
        payload = build_fix_payload(
            view["fields"],
            values,
            confirmed_keys={"content:lang:chap1.xhtml"},
        )
        self.assertEqual(payload["overrides"], {})
        self.assertEqual(payload["confirmed"], ["content:lang:chap1.xhtml"])

        values["content:img_alt:chap1.xhtml:1"] = "Figura nueva"
        payload = build_fix_payload(view["fields"], values)
        self.assertEqual(
            payload["overrides"], {"content:img_alt:chap1.xhtml:1": "Figura nueva"}
        )

        payload = build_fix_payload(
            view["fields"],
            values,
            decorative_keys={"content:img_alt:chap1.xhtml:1"},
        )
        self.assertEqual(
            payload["overrides"], {"content:img_alt:chap1.xhtml:1": ""}
        )

    def test_content_proposals_and_image_alt_payload(self):
        proposal_data = {
            "blocked": False,
            "input": {"name": "libro.epub"},
            "metadata": {},
            "proposals": [
                {
                    "key": "content:lang:chap1.xhtml",
                    "category": "content",
                    "content_kind": "html_lang",
                    "label": "Idioma de <html> — chap1.xhtml",
                    "value": 'lang="es" xml:lang="es"',
                    "description": 'Añadir lang="es" xml:lang="es" a <html>.',
                    "auto": False,
                    "requires_confirmation": True,
                    "editable_value": False,
                    "origin": "derived_content",
                    "finding_code": "LANGUAGE_TAGGING",
                    "note": "Declara el idioma.",
                },
                {
                    "key": "content:img_alt:chap1.xhtml:1",
                    "category": "content",
                    "content_kind": "image_alt",
                    "label": "Texto alternativo de «img.png» — chap1.xhtml",
                    "value": "",
                    "auto": False,
                    "requires_confirmation": False,
                    "editable_value": True,
                    "origin": "manual",
                    "finding_code": "IMG_ALT_MISSING",
                    "note": "Escríbelo o marca decorativa.",
                    "src": "img.png",
                },
            ],
            "pending": [],
        }
        view = build_metadata_fix_view(proposal_data)
        fields = {item["key"]: item for item in view["fields"]}
        lang = fields["content:lang:chap1.xhtml"]
        self.assertEqual(lang["kind"], "readonly")
        self.assertTrue(lang["requires_confirmation"])
        self.assertIn("Aplicar esta corrección", lang["confirm_label"])
        alt = fields["content:img_alt:chap1.xhtml:1"]
        self.assertEqual(alt["kind"], "image_alt")
        self.assertFalse(alt["requires_confirmation"])
        self.assertTrue(alt["editable_value"])

        # Sin confirmar ni escribir nada no se envía nada.
        payload = build_fix_payload(
            view["fields"],
            {
                "content:lang:chap1.xhtml": 'lang="es" xml:lang="es"',
                "content:img_alt:chap1.xhtml:1": "",
            },
        )
        self.assertEqual(
            payload, {"overrides": {}, "confirmed": [], "replace_fields": []}
        )

        payload = build_fix_payload(
            view["fields"],
            {
                "content:lang:chap1.xhtml": 'lang="es" xml:lang="es"',
                "content:img_alt:chap1.xhtml:1": "Figura de prueba",
            },
            confirmed_keys={"content:lang:chap1.xhtml"},
        )
        self.assertEqual(payload["confirmed"], ["content:lang:chap1.xhtml"])
        self.assertEqual(
            payload["overrides"],
            {"content:img_alt:chap1.xhtml:1": "Figura de prueba"},
        )

        payload = build_fix_payload(
            view["fields"],
            {"content:img_alt:chap1.xhtml:1": "Texto que se ignora"},
            decorative_keys={"content:img_alt:chap1.xhtml:1"},
        )
        self.assertEqual(
            payload["overrides"], {"content:img_alt:chap1.xhtml:1": ""}
        )

    def test_result_view_summarizes_changes_and_pending(self):
        report = {
            "status": "ok",
            "changed": True,
            "summary": {"changes": 1, "pending": 1},
            "changes": [
                {
                    "field": "dc:title",
                    "action": "add",
                    "before": "",
                    "after": "Título",
                    "origin": "derived_content",
                    "finding_code": "MISSING_TITLE",
                    "note": "Título ausente.",
                }
            ],
            "pending": [
                {
                    "key": "dcterms:conformsTo",
                    "field": "dcterms:conformsTo",
                    "finding_code": "MISSING_CONFORMANCE",
                    "message": "Confírmalo.",
                    "options": ["confirm", "skip"],
                }
            ],
            "verification": {
                "status": "ok",
                "summary": {"errors": 0, "warnings": 0},
                "resolved_codes": ["MISSING_TITLE"],
            },
            "output": {"name": "libro.corregido.epub"},
        }
        view = build_fix_result_view(report)
        self.assertTrue(view["changed"])
        self.assertIn("1 cambio(s)", view["summary_text"])
        self.assertIn("1 decisión(es)", view["summary_text"])
        self.assertEqual(view["change_rows"][0]["Campo"], "dc:title")
        self.assertEqual(view["change_rows"][0]["Origen"], "contenido del libro")
        self.assertEqual(view["pending_rows"][0]["Hallazgo"], "MISSING_CONFORMANCE")
        self.assertIn("MISSING_TITLE", view["verification_text"])
        self.assertEqual(view["output_name"], "libro.corregido.epub")

        unchanged = build_fix_result_view(
            {"changed": False, "changes": [], "pending": [], "verification": {}}
        )
        self.assertFalse(unchanged["changed"])
        self.assertIn("No hay cambios", unchanged["summary_text"])
        self.assertIn("Sin verificación", unchanged["verification_text"])


class TestAuditOnixView(unittest.TestCase):
    def test_manual_onix_fields_build_manual_dict(self):
        self.assertIsNone(build_audit_onix_manual({}))
        self.assertIsNone(
            build_audit_onix_manual({"summary": "   ", "high_contrast": False})
        )
        keys = {field["key"] for field in AUDIT_ONIX_FIELDS}
        self.assertIn("epub_accessibility", keys)
        self.assertIn("wcag_level", keys)
        self.assertIn("reading_without_sight", keys)
        manual = build_audit_onix_manual(
            {
                "epub_accessibility": "EPUB Accessibility 1.1",
                "wcag_version": "2.2",
                "wcag_level": "AA",
                "assessment_date": "20260131",
                "summary": "Resumen accesible.",
                "certification_url": "https://example.org/cert",
                "high_contrast": True,
                "dyslexia_readability": False,
            }
        )
        self.assertEqual(manual["epub_accessibility"], "EPUB Accessibility 1.1")
        self.assertEqual(manual["wcag_version"], "2.2")
        self.assertEqual(manual["wcag_level"], "AA")
        self.assertEqual(manual["assessment_date"], "20260131")
        self.assertEqual(manual["summary"], "Resumen accesible.")
        self.assertTrue(manual["high_contrast"])
        self.assertNotIn("dyslexia_readability", manual)


class TestManualReviewAndChecklistCsv(unittest.TestCase):
    def test_manual_review_rows_summary_export_and_markdown(self):
        checks = [
            {"label": "Contraste", "criterion": "WCAG 1.4.3", "note": "Manual"},
            {"label": "Lector de pantalla", "criterion": "WCAG 4.1.2", "note": "Manual"},
        ]
        rows = build_manual_review_rows(
            checks,
            statuses={0: "conforme", 1: "no conforme"},
            notes={0: "Revisado en navegador", 1: "Falla en encabezados"},
        )
        self.assertEqual(rows[0]["Estado"], "conforme")
        self.assertEqual(rows[1]["Nota"], "Falla en encabezados")
        summary = summarize_manual_review(rows)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["conformes"], 1)
        self.assertEqual(summary["no_conformes"], 1)
        self.assertEqual(summary["pendientes"], 0)

        export = build_manual_review_export(
            {"input": {"name": "libro.epub"}}, rows
        )
        self.assertEqual(export["schema"], "epub_manual_review/1")
        self.assertEqual(export["input"]["name"], "libro.epub")
        self.assertEqual(export["items"], rows)
        parsed = list(csv.DictReader(io.StringIO(manual_review_to_csv(rows))))
        self.assertEqual(parsed[0]["Comprobación"], "Contraste")
        self.assertEqual(parsed[1]["Estado"], "no conforme")

        markdown = audit_report_to_markdown(
            {
                "input": {"name": "libro.epub"},
                "manual_checks": checks,
                "manual_review": export,
            }
        )
        self.assertIn("## Registro de revisión manual", markdown)
        self.assertIn("Falla en encabezados", markdown)
        self.assertIn("1 conforme(s)", markdown)

        # Un estado desconocido vuelve a pendiente.
        fallback = build_manual_review_rows(checks, statuses={0: "raro"})
        self.assertEqual(fallback[0]["Estado"], "pendiente")

    def test_audit_checklist_csv(self):
        text = audit_checklist_to_csv(
            {
                "checklist": [
                    {
                        "id": "toc",
                        "label": "Índice",
                        "status": "presente",
                        "detail": "nav toc, 3 entradas",
                    }
                ]
            }
        )
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(rows[0]["ID"], "toc")
        self.assertEqual(rows[0]["Capacidad"], "Índice")
        self.assertEqual(rows[0]["Estado"], "presente")
        self.assertIn("3 entradas", rows[0]["Detalle"])


class TestPdfEpubView(unittest.TestCase):
    def test_text_and_caption_helpers(self):
        self.assertEqual(legal_source_label("manual"), "indicada manualmente")
        self.assertEqual(legal_source_label(None), "—")
        detail = preflight_detail(
            {
                "name": "libro.pdf",
                "pages": 12,
                "strategy": "auto",
                "language": "es",
                "approved_total": 4,
            }
        )
        self.assertIn("libro.pdf — 12 páginas", detail)
        self.assertIn("idioma detectado: es", detail)
        self.assertIn("siglas aprobadas encontradas: 4", detail)
        self.assertEqual(
            math_inventory_caption({"error": "roto"}),
            "MathML: no se pudo leer el inventario: roto",
        )
        self.assertIn(
            "2 aprobadas",
            math_inventory_caption(
                {"approved": 2, "pending": 1, "total": 3, "path": "math/a.json"}
            ),
        )
        self.assertEqual(math_inventory_caption(None), "")

    def test_legal_page_and_preview_rows(self):
        self.assertEqual(
            initial_legal_page({"default_legal_page": 6}, {}, 10), 6
        )
        self.assertEqual(initial_legal_page({}, {"legal_page": 99}, 10), 10)
        self.assertEqual(initial_legal_page({}, {}, 3), 3)
        rows = legal_preview_rows(
            {
                "title": "Obra",
                "creators": ["A", "B"],
                "isbn": "123",
                "isbns": ["123", "456"],
            }
        )
        by_field = {row["Campo"]: row["Valor"] for row in rows}
        self.assertEqual(by_field["Autoría"], "A, B")
        self.assertEqual(by_field["ISBN (todos)"], "123 ; 456")

    def test_metadata_and_onix_from_state(self):
        state = {
            "direct_title": " Título ",
            "direct_authors": "Autora Uno\n\nAutora Dos\n",
            "direct_publisher": "Editorial",
            "direct_onix_summary": "Resumen",
            "direct_onix_full_alt": True,
            "direct_onix_dyslexia": False,
        }
        meta = build_direct_metadata(state)
        self.assertEqual(meta["title"], "Título")
        self.assertEqual(meta["creators"], ["Autora Uno", "Autora Dos"])
        self.assertIsNone(build_onix_manual({}))
        onix = build_onix_manual(state)
        self.assertEqual(onix["summary"], "Resumen")
        self.assertTrue(onix["full_alt_text"])
        self.assertNotIn("dyslexia_readability", onix)

    def test_build_options_and_batch_zip(self):
        options = build_pdf_to_epub_options(
            {
                "direct_authors": "Autora",
                "direct_math_inventory_path": " math/a.json ",
                "direct_validate": False,
                "pdf_tag_words": True,
                "direct_onix_high_contrast": True,
            },
            language="es",
            detect_languages=True,
            language_candidates=["en", "fr"],
            only_with_doi=True,
            generate_sections=False,
            alt_policy="accessible",
            css_href="styles.css",
            single_profile="auto",
            metadata={"title": "Obra"},
            word_options={"mode": "Normal"},
        )
        self.assertIsInstance(options, PdfToEpubOptions)
        self.assertEqual(options.metadata["title"], "Obra")
        self.assertEqual(options.language_candidates, ("en", "fr"))
        self.assertFalse(options.epubcheck)
        self.assertEqual(options.math_inventory_path, "math/a.json")
        self.assertTrue(options.onix_manual["high_contrast"])

        payload = build_batch_zip(
            [
                {"ok": True, "result": {"epub_name": "a.epub", "epub": b"A"}},
                {"ok": False, "error": "x"},
                {"ok": True, "result": {"epub_name": "b.epub", "epub": b"B"}},
            ]
        )
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            self.assertEqual(zf.namelist(), ["a.epub", "b.epub"])
            self.assertEqual(zf.read("a.epub"), b"A")

    def test_resolve_audit_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            epub = root / "libro.epub"
            epub.write_bytes(b"x")
            self.assertEqual(resolve_audit_target(f'"{epub}"'), epub.resolve())
            self.assertEqual(
                resolve_audit_target("libro.epub", cwd=root), epub.resolve()
            )
            with self.assertRaises(FileNotFoundError):
                resolve_audit_target("no-existe.epub", cwd=root)
            with self.assertRaises(ValueError):
                resolve_audit_target("   ")


if __name__ == "__main__":
    unittest.main()
