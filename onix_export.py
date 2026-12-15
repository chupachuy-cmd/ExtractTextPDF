"""Exportación de metadatos ONIX de accesibilidad (Codelists Issue 70).

Genera un fragmento ONIX 3.0/3.1 con bloques ``ProductFormFeature``
(``ProductFormFeatureType`` 09 y códigos de la List 196) y un JSON de
auditoría con la evidencia de cada código. No inventa códigos ni declara
conformidad sin confirmación manual.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from lxml import etree

from accessibility_profile import (
    CODELIST_PATH,
    DESCRIPTION_REQUIRED,
    load_codelist_snapshot,
)

ONIX_NS = "http://ns.editeur.org/onix/3.0/reference"
ONIX_REFERENCE_NAMESPACE = ONIX_NS


def _codes() -> dict[str, str]:
    try:
        snapshot = load_codelist_snapshot()
        return snapshot.get("lists", {}).get("196", {}).get("codes", {})
    except Exception:  # noqa: BLE001
        return {}


def validate_onix_profile(
    profile: dict,
    *,
    codelist_path: Path | str | None = None,
) -> list[str]:
    """Comprueba códigos, duplicados y descripciones obligatorias."""
    issues: list[str] = []
    snapshot = load_codelist_snapshot(codelist_path)
    codes = snapshot.get("lists", {}).get("196", {}).get("codes", {})
    type_codes = snapshot.get("lists", {}).get("79", {}).get("codes", {})
    if "09" not in type_codes:
        issues.append("El snapshot no define List 79 código 09.")
    features = profile.get("features") or []
    seen: set[str] = set()
    for item in features:
        if not isinstance(item, dict):
            issues.append("Feature ONIX no es un objeto.")
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            issues.append("Feature ONIX sin código.")
            continue
        if code in seen:
            issues.append("Código ONIX List 196 duplicado: %s" % code)
        seen.add(code)
        if code not in codes:
            issues.append("Código ONIX List 196 desconocido en Issue 70: %s" % code)
            continue
        if code in DESCRIPTION_REQUIRED and not str(item.get("description") or "").strip():
            issues.append(
                "El código ONIX %s requiere ProductFormFeatureDescription." % code
            )
        if code == "91":
            value = str(item.get("description") or "").strip()
            if value and not re.match(r"^\d{8}$", value):
                issues.append("El código ONIX 91 requiere fecha YYYYMMDD: %s" % value)
        if code in ("89", "93", "94", "95", "96", "97"):
            value = str(item.get("description") or "").strip()
            if value and not re.match(r"^https?://\S+$", value, re.IGNORECASE):
                issues.append("El código ONIX %s requiere una URL http(s): %s" % (code, value))
    return issues


def build_onix_accessibility_xml(profile: dict) -> str:
    """Devuelve un fragmento ONIX ``<Product>`` con los ProductFormFeature."""
    issues = validate_onix_profile(profile)
    if issues:
        raise ValueError("Perfil ONIX inválido: " + "; ".join(issues))
    # lxml no admite namespace por defecto al crear con QName y prefijo; se usa
    # un namespace map con prefijo vacío para que el XML sea limpio.
    root = etree.Element(
        "{%s}Product" % ONIX_NS,
        nsmap={None: ONIX_NS},
    )
    comment = etree.Comment(
        " ONIX for Books Codelists Issue 70 · fragmento de accesibilidad "
        "(List 79 type=09 · List 196) "
    )
    root.append(comment)
    for item in profile.get("features") or []:
        feature = etree.SubElement(root, "{%s}ProductFormFeature" % ONIX_NS)
        type_el = etree.SubElement(
            feature, "{%s}ProductFormFeatureType" % ONIX_NS
        )
        type_el.text = "09"
        value_el = etree.SubElement(
            feature, "{%s}ProductFormFeatureValue" % ONIX_NS
        )
        value_el.text = str(item.get("code") or "")
        description = str(item.get("description") or "").strip()
        if description:
            desc_el = etree.SubElement(
                feature, "{%s}ProductFormFeatureDescription" % ONIX_NS
            )
            desc_el.text = description
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + etree.tostring(root, encoding="unicode", method="xml", pretty_print=True)
    )


def build_onix_audit(profile: dict) -> dict:
    """Payload JSON de auditoría (códigos emitidos, omitidos y evidencia)."""
    snapshot = load_codelist_snapshot()
    return {
        "schema": "makerhtmlcaps.onix_accessibility_audit/1",
        "codelist_issue": snapshot.get("issue", 70),
        "source_url": snapshot.get("source_url", ""),
        "source_doi": snapshot.get("doi", ""),
        "license_note": snapshot.get("license_note", ""),
        "book": profile.get("book") or {},
        "generated_at": profile.get("generated_at") or "",
        "features": profile.get("features") or [],
        "withheld": profile.get("withheld") or [],
        "not_applicable": profile.get("not_applicable") or [],
        "warnings": profile.get("warnings") or [],
        "evidence": profile.get("evidence") or {},
        "default_summary": profile.get("default_summary") or "",
    }


def export_onix_files(
    profile: dict,
    out_dir: Path | str,
    stem: str,
) -> dict:
    """Escribe ``<stem>_onix_accesibilidad.xml`` y ``.json`` en out_dir."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    xml_text = build_onix_accessibility_xml(profile)
    audit = build_onix_audit(profile)
    xml_path = out_dir / ("%s_onix_accesibilidad.xml" % stem)
    json_path = out_dir / ("%s_onix_accesibilidad.json" % stem)
    xml_path.write_text(xml_text, encoding="utf-8", newline="")
    json_path.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )
    return {
        "xml_path": str(xml_path),
        "json_path": str(json_path),
        "features": len(profile.get("features") or []),
    }
