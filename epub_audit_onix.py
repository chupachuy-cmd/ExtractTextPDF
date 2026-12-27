"""Puente de un informe ``epub_audit/1`` al perfil ONIX List 196 (Issue 70).

Solo declara códigos respaldados por la evidencia observada en la auditoría.
La conformidad, certificación y los códigos que requieren revisión manual
quedan en ``withheld`` hasta que se aporten explícitamente.
"""

from __future__ import annotations

from typing import Any

from accessibility_profile import build_accessibility_profile
from onix_export import build_onix_accessibility_xml, build_onix_audit


def build_audit_evidence(audit_report: dict[str, Any]) -> dict[str, bool]:
    """Deriva el mapa de evidencia de accesibilidad desde una auditoría."""
    report = audit_report or {}
    inventory = report.get("inventory") or {}
    checklist = {
        str(item.get("id") or ""): str(item.get("status") or "")
        for item in report.get("checklist") or []
    }
    nav = inventory.get("navigation") or {}
    package = inventory.get("package") or {}
    container = report.get("container") or {}
    spine_count = int(inventory.get("spine_count") or 0)
    drm = bool(container.get("drm_detected"))
    toc = checklist.get("toc") == "presente"
    return {
        "valid_epub": not any(
            item.get("severity") in ("blocker", "error")
            for item in report.get("findings") or []
        ),
        "toc": toc,
        "reading_order": checklist.get("reading_order") == "presente" and not drm,
        "short_alt_text": checklist.get("images_alt") == "presente",
        "mathml": checklist.get("mathml") == "presente",
        "described_math": False,
        "language_tagging": checklist.get("language") == "presente",
        "page_list": bool(nav.get("page_list")),
        "structural_navigation": toc and spine_count > 0,
        "aria_roles": checklist.get("aria") == "presente",
        "landmarks": checklist.get("landmarks") == "presente",
        "modifiable_appearance": package.get("layout") == "reflowable",
        "glossary": checklist.get("glossary") == "presente",
        "link_purposes": checklist.get("links") == "presente",
        "print_equivalent_pages": False,
    }


def build_onix_from_audit_report(
    audit_report: dict[str, Any],
    *,
    manual: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construye perfil, XML ONIX y JSON de auditoría desde ``epub_audit/1``."""
    report = audit_report or {}
    inventory = report.get("inventory") or {}
    metadata = inventory.get("metadata") or {}
    input_info = report.get("input") or {}
    book = {
        "title": metadata.get("title") or "",
        "language": metadata.get("language") or "",
        "epub_name": input_info.get("name") or "",
    }
    evidence = build_audit_evidence(report)
    profile = build_accessibility_profile(
        {"book": book},
        evidence=evidence,
        manual=manual,
        metadata={"title": book["title"]},
    )
    xml_text = build_onix_accessibility_xml(profile)
    audit = build_onix_audit(profile)
    return {
        "profile": profile,
        "onix_xml": xml_text,
        "onix_audit": audit,
    }
