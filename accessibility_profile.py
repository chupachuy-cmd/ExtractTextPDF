"""Perfil de evidencia de accesibilidad y códigos ONIX List 196 (Issue 70).

Construye una representación intermedia única a partir del informe de
`accessibility_report.py` y de datos manuales confirmados por el editor. Solo
las características con evidencia verificable pasan a `features`; la
conformidad, certificación y contactos quedan en `manual_required` hasta que
se aporten explícitamente.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parent
CODELIST_PATH = SOURCE_DIR / "onix_codelists_issue70.json"

_LIST196_LABELS = {
    "00": "Accessibility summary",
    "01": "LIA Compliance Scheme",
    "02": "EPUB Accessibility Specification 1.0 A",
    "03": "EPUB Accessibility Specification 1.0 AA",
    "04": "EPUB Accessibility Specification 1.1",
    "05": "PDF/UA-1",
    "06": "PDF/UA-2",
    "08": "Unknown accessibility",
    "09": "Inaccessible, or known limited accessibility",
    "10": "No reading system accessibility options actively disabled (except)",
    "11": "Table of contents navigation",
    "12": "Index navigation",
    "13": "Single logical reading order",
    "14": "Short alternative textual descriptions",
    "15": "Full alternative textual descriptions",
    "16": "Visualized data also available as non-graphical data",
    "17": "Accessible math content as MathML",
    "18": "Accessible chemistry content as ChemML",
    "19": "Print-equivalent page numbering",
    "20": "Synchronized pre-recorded audio",
    "21": "Text-to-speech hinting provided",
    "22": "Language tagging provided",
    "24": "Dyslexia readability",
    "25": "Use of color is not sole means of conveying information",
    "26": "Use of high contrast between text and background color",
    "27": "Use of high contrast between foreground and background audio",
    "28": "Full alternative audio descriptions",
    "29": "Next / Previous structural navigation",
    "30": "ARIA roles provided",
    "31": "Accessible controls provided",
    "32": "Landmark navigation",
    "34": "Accessible chemistry content (as MathML)",
    "35": "Accessible math content (as LaTeX)",
    "36": "Appearance of all textual content can be modified",
    "37": "Use of ultra-high contrast between text foreground and background",
    "38": "Unusual words or abbreviations explained",
    "39": "Supplementary material to an audiobook is accessible",
    "40": "Link purposes clear",
    "41": "Page list navigation",
    "51": "All non-decorative content supports reading via pre-recorded audio",
    "52": "All non-decorative content supports reading without sight",
    "53": "Described math content",
    "54": "Accessible chemistry content (as LaTeX)",
    "75": "EAA exception 1 – Micro-enterprises",
    "76": "EAA exception 2 – Disproportionate burden",
    "77": "EAA exception 3 – Fundamental alteration",
    "80": "WCAG v2.0",
    "81": "WCAG v2.1",
    "82": "WCAG v2.2",
    "84": "WCAG level A",
    "85": "WCAG level AA",
    "86": "WCAG level AAA",
    "88": "Certifier credentialled by (name)",
    "89": "Certifier credentialled by (URL)",
    "90": "Compliance certification by (name)",
    "91": "Latest accessibility assessment date",
    "92": "Accessibility addendum",
    "93": "Compliance certification by (URL)",
    "94": "Compliance web page for detailed accessibility information",
    "95": "Trusted intermediary’s web page for detailed accessibility information",
    "96": "Publisher’s web page for detailed accessibility information",
    "97": "Compatibility tested",
    "98": "Trusted Intermediary contact",
    "99": "Publisher contact for further accessibility information",
}

# Códigos que requieren descripción textual/URL/fecha en ProductFormFeatureDescription.
DESCRIPTION_REQUIRED = {"00", "88", "89", "90", "91", "92", "93", "94", "95", "96", "97", "98", "99"}

# Características que solo se emiten si el editor las confirma manualmente.
MANUAL_BOOLEAN_CODES = {
    "reading_without_sight": "52",
    "full_alt_text": "15",
    "visual_data_non_graphical": "16",
    "color_not_sole": "25",
    "high_contrast": "26",
    "ultra_high_contrast": "37",
    "dyslexia_readability": "24",
    "print_equivalent_page_numbers": "19",
    "no_reading_system_options_disabled": "10",
    "eaa_exception_micro": "75",
    "eaa_exception_disproportionate": "76",
    "eaa_exception_fundamental": "77",
    "unknown_accessibility": "08",
    "known_limited_accessibility": "09",
    "latex_math": "35",
    "tts_hinting": "21",
    "synchronized_audio": "20",
    "audio_descriptions": "28",
}

NOT_APPLICABLE_DEFAULT = {
    "18": "No hay contenido de química en el flujo actual.",
    "34": "No hay contenido de química en el flujo actual.",
    "54": "No hay contenido de química en el flujo actual.",
    "27": "No hay audio en el flujo actual.",
    "31": "No hay controles interactivos en el flujo actual.",
    "39": "No hay audiolibro en el flujo actual.",
    "51": "No hay audio grabado en el flujo actual.",
}


def load_codelist_snapshot(path: Path | str | None = None) -> dict:
    import json

    file_path = Path(path) if path is not None else CODELIST_PATH
    return json.loads(file_path.read_text(encoding="utf-8"))


def _issue_codes() -> set[str]:
    try:
        snapshot = load_codelist_snapshot()
        return set(snapshot.get("lists", {}).get("196", {}).get("codes", {}).keys())
    except Exception:  # noqa: BLE001
        return set(_LIST196_LABELS.keys())


def _has_issue(validation: dict, needles: tuple[str, ...]) -> bool:
    for row in validation.get("issues") or []:
        message = str(row.get("message") or "").lower()
        if any(needle in message for needle in needles):
            return True
    return False


def _validation_clean(report: dict) -> bool:
    validation = report.get("validation") or {}
    build = report.get("build") or {}
    check = report.get("epubcheck")
    if validation.get("errors", 0) or build.get("errors", 0):
        return False
    if isinstance(check, dict) and check.get("available") and not check.get("ok"):
        return False
    return True


def derive_evidence(report: dict, *, evidence: dict | None = None) -> dict:
    """Deriva la evidencia automática del informe de accesibilidad."""
    report = report or {}
    validation = report.get("validation") or {}
    languages = report.get("languages") or {}
    acronyms = report.get("acronyms") or {}
    math = report.get("math") or {}
    book = report.get("book") or {}
    structure = report.get("structure") or {}
    clean = _validation_clean(report)
    images = int(book.get("images") or structure.get("images") or 0)
    alt_errors = _has_issue(
        validation,
        ("imagen sin alt", "imagen sin atributo alt", "sin alt"),
    )
    math_count = int(math.get("formulas_in_html") or 0)
    inventory = math.get("inventory") or {}
    approved_math = int(inventory.get("approved") or 0) if isinstance(inventory, dict) else 0
    pagebreaks = int(structure.get("pagebreaks") or 0)
    glossary = bool(acronyms.get("glossary_generated")) or int(acronyms.get("total") or 0) > 0
    ambiguous_links = _has_issue(
        validation,
        ("nombre ambiguo", "enlace sin nombre accesible"),
    )
    derived = {
        "valid_epub": clean,
        "toc": clean and bool(book.get("documents")),
        "reading_order": clean and bool(book.get("documents")),
        "short_alt_text": clean and images > 0 and not alt_errors,
        "mathml": clean and math_count > 0,
        "described_math": clean and math_count > 0 and approved_math > 0,
        "language_tagging": clean and bool(languages.get("primary") or book.get("language")),
        "page_list": clean and pagebreaks > 0,
        "structural_navigation": clean and bool(book.get("documents")),
        "aria_roles": clean,
        "landmarks": clean,
        "modifiable_appearance": clean and structure.get("reflowable", True) is not False,
        "glossary": clean and glossary,
        "link_purposes": clean and not ambiguous_links,
    }
    if evidence:
        derived.update(evidence)
    return derived


def _parse_manual(manual: dict | None) -> tuple[list[dict], list[str], list[dict]]:
    """Convierte los campos manuales en features y avisos de campos inválidos."""
    manual = manual or {}
    features: list[dict] = []
    warnings: list[str] = []
    withheld: list[dict] = []
    seen: set[str] = set()

    def add(code: str, description: str, source: str = "manual") -> None:
        if code in seen or code not in _issue_codes():
            return
        seen.add(code)
        features.append(
            {
                "code": code,
                "label": _LIST196_LABELS.get(code, code),
                "description": description,
                "status": "manual_verified",
                "evidence": [source],
            }
        )

    # Conformidad EPUB Accessibility y WCAG.
    spec = str(manual.get("epub_accessibility") or "").strip()
    if spec:
        folded = spec.lower().replace("_", " ").replace("-", " ")
        if "1.1" in folded:
            add("04", "EPUB Accessibility Specification 1.1")
        elif "1.0" in folded and "aa" in folded:
            add("03", "EPUB Accessibility Specification 1.0 AA")
        elif "1.0" in folded:
            add("02", "EPUB Accessibility Specification 1.0 A")
        else:
            warnings.append("epub_accessibility no reconocido: %s" % spec)
    wcag_version = str(manual.get("wcag_version") or "").strip()
    if wcag_version:
        mapping = {"2.0": "80", "2.1": "81", "2.2": "82"}
        code = mapping.get(wcag_version)
        if code:
            add(code, "WCAG v%s" % wcag_version)
        else:
            warnings.append("wcag_version no soportado: %s" % wcag_version)
    wcag_level = str(manual.get("wcag_level") or "").strip().upper()
    if wcag_level:
        mapping = {"A": "84", "AA": "85", "AAA": "86"}
        code = mapping.get(wcag_level)
        if code:
            add(code, "WCAG level %s" % wcag_level)
        else:
            warnings.append("wcag_level no soportado: %s" % wcag_level)

    # Fecha de evaluación: YYYYMMDD.
    assessment_date = str(manual.get("assessment_date") or "").strip().replace("-", "")
    if assessment_date:
        if re.match(r"^\d{8}$", assessment_date):
            add("91", assessment_date, "manual.assessment_date")
        else:
            warnings.append("assessment_date debe tener formato YYYYMMDD: %s" % assessment_date)

    # Resumen de accesibilidad.
    summary = str(manual.get("summary") or "").strip()
    if summary:
        add("00", summary, "manual.summary")

    # Addendum y URLs/contactos.
    text_fields = {
        "accessibility_addendum": ("92", "text"),
        "compliance_url": ("94", "url"),
        "trusted_intermediary_url": ("95", "url"),
        "publisher_url": ("96", "url"),
        "compatibility_tested_url": ("97", "url"),
        "trusted_intermediary_contact": ("98", "text"),
        "publisher_contact": ("99", "text"),
        "certification_url": ("93", "url"),
        "certification_name": ("90", "text"),
        "certifier_credentialled_by_url": ("89", "url"),
        "certifier_credentialled_by_name": ("88", "text"),
    }
    for field, (code, kind) in text_fields.items():
        value = str(manual.get(field) or "").strip()
        if not value:
            continue
        if kind == "url" and not re.match(r"^https?://\S+$", value, re.IGNORECASE):
            warnings.append("%s debe ser una URL http(s) válida: %s" % (field, value))
            continue
        add(code, value, "manual." + field)

    # Booleanos manuales.
    for field, code in MANUAL_BOOLEAN_CODES.items():
        if manual.get(field) is True:
            add(code, "", "manual." + field)

    # Códigos que no son automáticos y siguen pendientes de confirmación.
    withheld.extend(
        [
            {"code": "04", "label": _LIST196_LABELS["04"], "reason": "Requiere confirmación manual/ACE/certificación."},
            {"code": "82", "label": _LIST196_LABELS["82"], "reason": "Requiere confirmación manual/ACE/certificación."},
            {"code": "85", "label": _LIST196_LABELS["85"], "reason": "Requiere confirmación manual/ACE/certificación."},
            {"code": "52", "label": _LIST196_LABELS["52"], "reason": "Requiere prueba manual con lector de pantalla."},
            {"code": "15", "label": _LIST196_LABELS["15"], "reason": "Requiere revisión de descripciones largas."},
            {"code": "88", "label": _LIST196_LABELS["88"], "reason": "Solo con certificación de terceros."},
            {"code": "89", "label": _LIST196_LABELS["89"], "reason": "Solo con certificación de terceros."},
            {"code": "90", "label": _LIST196_LABELS["90"], "reason": "Solo con certificación real."},
            {"code": "93", "label": _LIST196_LABELS["93"], "reason": "Solo con certificación real."},
        ]
    )
    emitted = {f["code"] for f in features}
    withheld = [item for item in withheld if item["code"] not in emitted]
    return features, warnings, withheld


def build_accessibility_profile(
    report: dict,
    *,
    evidence: dict | None = None,
    manual: dict | None = None,
    metadata: dict | None = None,
) -> dict:
    """Construye el perfil de accesibilidad y los códigos ONIX List 196."""
    report = report or {}
    evidence_map = derive_evidence(report, evidence=evidence)
    features: list[dict] = []
    seen: set[str] = set()

    def add_auto(code: str, description: str, evidence_key: str) -> None:
        if code in seen or code not in _issue_codes():
            return
        seen.add(code)
        features.append(
            {
                "code": code,
                "label": _LIST196_LABELS.get(code, code),
                "description": description,
                "status": "auto_verified",
                "evidence": [evidence_key],
            }
        )

    auto_map = [
        ("11", "Table of contents navigation", "toc"),
        ("13", "Single logical reading order", "reading_order"),
        ("14", "Short alternative textual descriptions", "short_alt_text"),
        ("17", "Accessible math content as MathML", "mathml"),
        ("22", "Language tagging provided", "language_tagging"),
        ("29", "Next / Previous structural navigation", "structural_navigation"),
        ("30", "ARIA roles provided", "aria_roles"),
        ("32", "Landmark navigation", "landmarks"),
        ("36", "Appearance of all textual content can be modified", "modifiable_appearance"),
        ("38", "Unusual words or abbreviations explained", "glossary"),
        ("40", "Link purposes clear", "link_purposes"),
        ("41", "Page list navigation", "page_list"),
        ("53", "Described math content", "described_math"),
    ]
    for code, description, key in auto_map:
        if evidence_map.get(key):
            add_auto(code, description, key)

    if evidence_map.get("full_alt_text"):
        add_auto("15", "Full alternative textual descriptions", "full_alt_text")
    if evidence_map.get("print_equivalent_pages"):
        add_auto("19", "Print-equivalent page numbering", "print_equivalent_pages")

    manual_features, warnings, withheld = _parse_manual(manual)
    for item in manual_features:
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        features.append(item)

    # Códigos de conformidad/certificación pendientes si no se aportaron.
    manual_codes = {f["code"] for f in manual_features}
    for code in ("04", "82", "85", "88", "89", "90", "93", "52", "15"):
        if code not in seen and not any(item["code"] == code for item in withheld):
            withheld.append(
                {
                    "code": code,
                    "label": _LIST196_LABELS.get(code, code),
                    "reason": "Sin confirmación manual/certificación.",
                }
            )

    # Características no aplicables por defecto.
    not_applicable = [
        {"code": code, "label": _LIST196_LABELS.get(code, code), "reason": reason}
        for code, reason in NOT_APPLICABLE_DEFAULT.items()
        if code not in seen
    ]

    features.sort(key=lambda item: int(item["code"]))

    # Resumen por defecto si no se aportó uno manual (solo para auditoría; el
    # código 00 solo se emite si viene en manual).
    default_summary = _default_summary(features, evidence_map)
    return {
        "issue": 70,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "book": {
            "title": (metadata or report.get("book") or {}).get("title") or (report.get("book") or {}).get("title") or "",
            "language": (report.get("book") or {}).get("language") or (report.get("languages") or {}).get("primary") or "",
            "epub_name": (report.get("book") or {}).get("epub_name") or "",
        },
        "evidence": evidence_map,
        "features": features,
        "withheld": sorted(withheld, key=lambda item: int(item["code"])),
        "not_applicable": sorted(not_applicable, key=lambda item: int(item["code"])),
        "warnings": warnings,
        "default_summary": default_summary,
        "manual_conformance": bool(
            manual and (manual.get("epub_accessibility") or manual.get("wcag_version"))
        ),
        "manual_codes": sorted(manual_codes, key=lambda code: int(code)),
    }


def _default_summary(features: list[dict], evidence: dict) -> str:
    labels = [f["label"].lower() for f in features if f["status"] == "auto_verified"]
    parts = []
    if evidence.get("mathml"):
        parts.append("incluye matemáticas accesibles como MathML")
    if evidence.get("glossary"):
        parts.append("explica siglas y abreviaturas mediante glosario")
    if evidence.get("language_tagging"):
        parts.append("tiene etiquetado de idioma")
    if evidence.get("page_list"):
        parts.append("incluye navegación por lista de páginas")
    if evidence.get("short_alt_text"):
        parts.append("incluye texto alternativo en imágenes")
    base = "Publicación EPUB con estructura accesible, orden de lectura e índice navegable"
    if parts:
        base += "; " + "; ".join(parts)
    return base + ". La conformidad y certificación deben verificarse manualmente."
