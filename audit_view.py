"""Vista previa pura (sin Streamlit) del informe de auditoría de EPUB."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from epub_metadata_fix import ACCESS_MODES, ACCESSIBILITY_FEATURES, HAZARD_VALUES

SEVERITY_OPTIONS = ["Todos", "blocker", "error", "warning", "info"]

FIX_FIELD_LABELS = {
    "dc:title": "Título (dc:title)",
    "dc:language": "Idioma (dc:language)",
    "dc:identifier": "Identificador (dc:identifier)",
    "dcterms:modified": "Última modificación (dcterms:modified)",
    "schema:accessMode": "Modos de acceso (schema:accessMode)",
    "schema:accessModeSufficient": "Modo suficiente (schema:accessModeSufficient)",
    "schema:accessibilityFeature": "Características de accesibilidad (schema:accessibilityFeature)",
    "schema:accessibilityHazard": "Peligros de accesibilidad (schema:accessibilityHazard)",
    "schema:accessibilitySummary": "Resumen de accesibilidad (schema:accessibilitySummary)",
    "pageBreakSource": "Origen de saltos de página (pageBreakSource)",
    "dcterms:conformsTo": "Conformidad (dcterms:conformsTo)",
    "dc:creator": "Autoría (dc:creator)",
    "dc:contributor": "Colaboración (dc:contributor)",
    "dc:publisher": "Editorial (dc:publisher)",
    "dc:date": "Fecha (dc:date)",
    "dc:description": "Descripción (dc:description)",
    "dc:rights": "Derechos (dc:rights)",
    "dc:subject": "Materias (dc:subject)",
    "package:unique-identifier": "Identificador único del paquete (unique-identifier)",
    "package:xml:lang": "Idioma del paquete (xml:lang)",
}

FIX_ORIGIN_LABELS = {
    "derived_evidence": "evidencia del contenido",
    "derived_content": "contenido del libro",
    "user_input": "confirmado por la persona",
    "convention": "convención EPUB",
    "filename": "nombre del archivo",
    "manual": "revisión manual",
    "existing": "valor actual existente",
}

_FIX_MULTISELECT_FIELDS = {
    "schema:accessMode": list(ACCESS_MODES),
    "schema:accessibilityFeature": sorted(ACCESSIBILITY_FEATURES),
}
_FIX_SELECT_FIELDS = {
    "schema:accessibilityHazard": list(HAZARD_VALUES),
    "schema:accessModeSufficient": [
        "textual",
        "visual",
        "textual,visual",
        "textual,auditory",
        "textual,tactile",
    ],
}
_FIX_TEXTAREA_FIELDS = {"schema:accessibilitySummary"}
_FIX_READONLY_FIELDS = {
    "dc:identifier",
    "package:unique-identifier",
    "package:xml:lang",
}

AUDIT_ONIX_FIELDS = [
    {
        "key": "epub_accessibility",
        "label": "Conformidad EPUB Accessibility (código 04)",
        "kind": "select",
        "options": [
            "",
            "EPUB Accessibility 1.1",
            "EPUB Accessibility 1.0 AA",
            "EPUB Accessibility 1.0 A",
        ],
    },
    {
        "key": "wcag_version",
        "label": "Versión WCAG (código 80/81/82)",
        "kind": "select",
        "options": ["", "2.0", "2.1", "2.2"],
    },
    {
        "key": "wcag_level",
        "label": "Nivel WCAG (código 84/85/86)",
        "kind": "select",
        "options": ["", "A", "AA", "AAA"],
    },
    {
        "key": "assessment_date",
        "label": "Fecha de evaluación (AAAAMMDD, código 91)",
        "kind": "text",
        "placeholder": "20260131",
    },
    {
        "key": "summary",
        "label": "Resumen de accesibilidad (código 00)",
        "kind": "textarea",
    },
    {
        "key": "certification_name",
        "label": "Certificación: nombre (código 90)",
        "kind": "text",
    },
    {
        "key": "certification_url",
        "label": "Certificación: URL (código 93)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "certifier_credentialled_by_name",
        "label": "Certificador acreditado: nombre (código 88)",
        "kind": "text",
    },
    {
        "key": "certifier_credentialled_by_url",
        "label": "Certificador acreditado: URL (código 89)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "compliance_url",
        "label": "Web de cumplimiento (código 94)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "publisher_url",
        "label": "Web del editor (código 96)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "compatibility_tested_url",
        "label": "Compatibilidad probada (código 97)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "trusted_intermediary_url",
        "label": "Intermediario de confianza: URL (código 95)",
        "kind": "text",
        "placeholder": "https://…",
    },
    {
        "key": "publisher_contact",
        "label": "Contacto del editor (código 99)",
        "kind": "text",
    },
    {
        "key": "trusted_intermediary_contact",
        "label": "Contacto intermediario (código 98)",
        "kind": "text",
    },
    {
        "key": "accessibility_addendum",
        "label": "Addendum de accesibilidad (código 92)",
        "kind": "textarea",
    },
    {
        "key": "reading_without_sight",
        "label": "Lectura sin vista verificada (código 52)",
        "kind": "checkbox",
    },
    {
        "key": "full_alt_text",
        "label": "Descripciones alternativas completas (código 15)",
        "kind": "checkbox",
    },
    {
        "key": "color_not_sole",
        "label": "El color no es el único medio (código 25)",
        "kind": "checkbox",
    },
    {
        "key": "high_contrast",
        "label": "Contraste alto verificado (código 26)",
        "kind": "checkbox",
    },
    {
        "key": "print_equivalent_page_numbers",
        "label": "Paginación impresa equivalente (código 19)",
        "kind": "checkbox",
    },
    {
        "key": "no_reading_system_options_disabled",
        "label": "Sin opciones del lector desactivadas (código 10)",
        "kind": "checkbox",
    },
    {
        "key": "ultra_high_contrast",
        "label": "Contraste ultra alto verificado (código 37)",
        "kind": "checkbox",
    },
    {
        "key": "dyslexia_readability",
        "label": "Legibilidad para dislexia verificada (código 24)",
        "kind": "checkbox",
    },
]


def build_audit_onix_manual(state: dict[str, Any] | None) -> dict[str, Any] | None:
    """Traduce el estado de los campos manuales ONIX a ``manual`` del perfil."""
    state = state or {}
    manual: dict[str, Any] = {}
    for field in AUDIT_ONIX_FIELDS:
        key = field["key"]
        value = state.get(key)
        if field["kind"] == "checkbox":
            if bool(value):
                manual[key] = True
            continue
        text = str(value if value is not None else "").strip()
        if text:
            manual[key] = text
    return manual or None


MANUAL_REVIEW_STATUS_OPTIONS = ["pendiente", "conforme", "no conforme", "no aplica"]


def build_manual_review_rows(
    manual_checks: list[dict[str, Any]] | None,
    statuses: dict[Any, Any] | None = None,
    notes: dict[Any, Any] | None = None,
) -> list[dict[str, str]]:
    """Combina las comprobaciones manuales con estado y nota de la persona."""
    statuses = statuses or {}
    notes = notes or {}
    rows: list[dict[str, str]] = []
    for index, check in enumerate(manual_checks or []):
        status = str(
            statuses.get(index, statuses.get(str(index), "pendiente")) or "pendiente"
        )
        if status not in MANUAL_REVIEW_STATUS_OPTIONS:
            status = "pendiente"
        note = str(notes.get(index, notes.get(str(index), "")) or "").strip()
        rows.append(
            {
                "Comprobación": str(check.get("label") or ""),
                "Criterio": str(check.get("criterion") or ""),
                "Estado": status,
                "Nota": note,
            }
        )
    return rows


def summarize_manual_review(rows: list[dict[str, str]] | None) -> dict[str, int]:
    rows = list(rows or [])
    counts = {status: 0 for status in MANUAL_REVIEW_STATUS_OPTIONS}
    for row in rows:
        status = str(row.get("Estado") or "pendiente")
        if status in counts:
            counts[status] += 1
    return {
        "total": len(rows),
        "pendientes": counts["pendiente"],
        "conformes": counts["conforme"],
        "no_conformes": counts["no conforme"],
        "no_aplica": counts["no aplica"],
    }


def build_manual_review_export(
    report: dict[str, Any], rows: list[dict[str, str]]
) -> dict[str, Any]:
    """Payload serializable del registro de revisión manual."""
    return {
        "schema": "epub_manual_review/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input": dict((report or {}).get("input") or {}),
        "items": list(rows or []),
        "summary": summarize_manual_review(rows),
    }


def manual_review_to_csv(rows: list[dict[str, str]] | None) -> str:
    columns = ["Comprobación", "Criterio", "Estado", "Nota"]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows or []:
        writer.writerow({column: row.get(column, "") for column in columns})
    return buffer.getvalue()


FIX_OPTIONAL_FIELDS = [
    {
        "key": "dc:creator",
        "label": "Autoría (dc:creator)",
        "kind": "textarea",
        "help": "Una persona por línea; se añade solo si no existe.",
    },
    {
        "key": "dc:publisher",
        "label": "Editorial (dc:publisher)",
        "kind": "text",
        "help": "Se añade solo si no existe.",
    },
    {
        "key": "dc:date",
        "label": "Fecha (dc:date)",
        "kind": "text",
        "help": "Por ejemplo, 2026 o 2026-01-31.",
    },
    {
        "key": "dc:description",
        "label": "Descripción (dc:description)",
        "kind": "textarea",
        "help": "Sinopsis o descripción del libro.",
    },
    {
        "key": "dc:rights",
        "label": "Derechos (dc:rights)",
        "kind": "text",
        "help": "Declaración de derechos de uso.",
    },
]


def build_audit_report_view(
    report: dict[str, Any],
    *,
    severity: str = "Todos",
) -> dict[str, Any]:
    """Convierte el informe ``epub_audit/1`` en datos listos para pintar.

    No importa Streamlit ni modifica el informe; toda la lógica de textos,
    métricas, filtros y filas se puede probar con un diccionario.
    """
    container = report.get("container") or {}
    inventory = report.get("inventory") or {}
    summary = report.get("summary") or {}
    content = inventory.get("content") or {}
    metadata = inventory.get("metadata") or {}
    package = inventory.get("package") or {}

    blockers = int(summary.get("blockers", 0))
    errors = int(summary.get("errors", 0))
    warnings = int(summary.get("warnings", 0))
    status = report.get("status")
    if status == "errors":
        status_kind = "error"
        status_message = (
            "La auditoría encontró %d bloqueante(s) y %d error(es)."
            % (blockers, errors)
        )
    elif status == "warnings":
        status_kind = "warning"
        status_message = "La auditoría encontró %d advertencia(s)." % warnings
    else:
        status_kind = "success"
        status_message = (
            "La auditoría automática no encontró errores ni advertencias."
        )

    checklist_rows = [
        {
            "Capacidad": item.get("label") or item.get("id"),
            "Estado": item.get("status"),
            "Detalle": item.get("detail") or "",
        }
        for item in report.get("checklist") or []
    ]

    findings = list(report.get("findings") or [])
    choice = severity if severity in SEVERITY_OPTIONS else "Todos"
    finding_rows = [
        {
            "Severidad": item.get("severity"),
            "Código": item.get("code"),
            "Criterio": item.get("criterion"),
            "Archivo": item.get("file") or "—",
            "Fuente": item.get("source") or "",
            "Mensaje": item.get("message"),
            "Sugerencia": item.get("fix_hint") or "",
        }
        for item in findings
        if choice == "Todos" or item.get("severity") == choice
    ]

    manual_check_rows = [
        {
            "Comprobación": item.get("label"),
            "Criterio": item.get("criterion"),
            "Nota": item.get("note"),
        }
        for item in report.get("manual_checks") or []
    ]

    epubcheck_view = None
    check = report.get("epubcheck")
    if check is not None:
        if not check.get("available"):
            level = "info"
            message = "EPUBCheck no disponible: %s" % (check.get("output") or "—")
        elif check.get("ok"):
            level = "success"
            message = "EPUBCheck: sin errores."
        else:
            level = "warning"
            message = (
                "EPUBCheck encontró problemas (código %s)."
                % check.get("returncode")
            )
        epubcheck_view = {
            "level": level,
            "message": message,
            "output": check.get("output") or "",
        }

    ace_view = None
    ace = report.get("ace")
    if ace is not None:
        counts = ace.get("counts") or {}
        violations = list(ace.get("violations") or [])
        total = int(counts.get("total", len(violations)))
        if not ace.get("available"):
            level = "info"
            message = "Ace by DAISY no disponible: %s" % (ace.get("output") or "—")
        elif ace.get("returncode") not in (0, None):
            level = "warning"
            message = (
                "Ace by DAISY terminó con errores (código %s)."
                % ace.get("returncode")
            )
        elif total == 0:
            level = "success"
            message = "Ace by DAISY: sin violaciones automáticas."
        else:
            level = "warning"
            message = (
                "Ace by DAISY encontró %d violación(es): %d crítica(s), "
                "%d grave(s), %d moderada(s), %d menor(es)."
                % (
                    total,
                    int(counts.get("critical", 0)),
                    int(counts.get("serious", 0)),
                    int(counts.get("moderate", 0)),
                    int(counts.get("minor", 0)),
                )
            )
        ace_view = {
            "level": level,
            "message": message,
            "version": ace.get("version") or "",
            "output": ace.get("output") or "",
            "violation_rows": [
                {
                    "Regla": item.get("rule"),
                    "Impacto": item.get("impact"),
                    "Archivo": item.get("file") or "—",
                    "Descripción": item.get("description") or "",
                    "Selector": item.get("selector") or "",
                    "Ayuda": item.get("help_url") or "",
                }
                for item in violations
            ],
        }

    return {
        "metrics": {
            "version": container.get("version") or "—",
            "documents": content.get("documents", 0),
            "images": content.get("images", 0),
            "errors": errors + blockers,
            "warnings": warnings,
        },
        "caption": (
            "Título: %s · Idioma: %s · Layout: %s · Cifrado: %s"
            % (
                metadata.get("title") or "—",
                metadata.get("language") or "—",
                package.get("layout") or "—",
                "sí" if container.get("encrypted") else "no",
            )
        ),
        "status_kind": status_kind,
        "status_message": status_message,
        "limitations": list(report.get("limitations") or []),
        "checklist_rows": checklist_rows,
        "findings": findings,
        "finding_rows": finding_rows,
        "manual_check_rows": manual_check_rows,
        "stem": (report.get("input") or {}).get("name") or "epub",
        "epubcheck": epubcheck_view,
        "ace": ace_view,
        "claims": inventory.get("claims") or {},
        "inventory": inventory,
    }


# --------------------------------------------------------------------------- #
# Vista de corrección de metadatos
# --------------------------------------------------------------------------- #


def _fix_field_descriptor(proposal: dict[str, Any]) -> dict[str, Any]:
    key = str(proposal.get("key") or proposal.get("field") or "")
    value = proposal.get("value")
    category = str(proposal.get("category") or "metadata")
    content_kind = str(proposal.get("content_kind") or "")
    kind = "text"
    options: list[str] = []
    auto = bool(proposal.get("auto"))
    requires_confirmation = not auto
    label = FIX_FIELD_LABELS.get(key, key)
    confirm_label = ""
    is_existing = bool(proposal.get("is_existing"))
    if category == "content" and content_kind == "image_alt":
        kind = "image_alt"
        value = str(proposal.get("current_value") or "") if is_existing else ""
        requires_confirmation = False
        label = str(proposal.get("label") or key)
    elif category == "content":
        kind = "readonly"
        value = str(proposal.get("description") or proposal.get("value") or "")
        requires_confirmation = bool(proposal.get("requires_confirmation", True))
        label = str(proposal.get("label") or key)
        confirm_label = "Aplicar esta corrección: %s" % label
    elif key in _FIX_MULTISELECT_FIELDS:
        kind = "multiselect"
        options = list(_FIX_MULTISELECT_FIELDS[key])
        if isinstance(value, (list, tuple, set)):
            value = [str(item) for item in value]
        else:
            value = [str(value)] if value else []
        for item in value:
            if item not in options:
                options.append(item)
    elif key in _FIX_SELECT_FIELDS:
        kind = "select"
        options = list(_FIX_SELECT_FIELDS[key])
        value = str(value or "")
        if value and value not in options:
            options.append(value)
    elif key in _FIX_TEXTAREA_FIELDS:
        kind = "textarea"
        value = str(value or "")
    elif key in _FIX_READONLY_FIELDS:
        kind = "readonly"
        value = str(value or "")
    else:
        value = str(value or "")
    origin = str(proposal.get("origin") or "")
    return {
        "key": key,
        "field": str(proposal.get("field") or key),
        "label": label,
        "kind": kind,
        "value": value,
        "options": options,
        "auto": auto,
        "requires_confirmation": requires_confirmation,
        "pending_missing_evidence": bool(proposal.get("pending_missing_evidence")),
        "finding_code": str(proposal.get("finding_code") or ""),
        "origin": origin,
        "origin_label": FIX_ORIGIN_LABELS.get(origin, origin or "—"),
        "note": str(proposal.get("note") or ""),
        "candidates": [
            str(item.get("value") if isinstance(item, dict) else item)
            for item in proposal.get("candidates") or []
        ],
        "category": category,
        "content_kind": content_kind,
        "editable_value": bool(proposal.get("editable_value")),
        "confirm_label": confirm_label,
        "is_existing": is_existing,
        "preview_diff": str(proposal.get("preview_diff") or ""),
    }


def _existing_metadata_fields(
    proposal_data: dict[str, Any], seen_keys: set[str]
) -> list[dict[str, Any]]:
    metadata = proposal_data.get("metadata") or {}
    claims = proposal_data.get("claims") or {}
    fields: list[dict[str, Any]] = []

    def add(
        key: str,
        value: Any,
        kind: str = "text",
        options: list[str] | None = None,
    ) -> None:
        if key in seen_keys:
            return
        if value is None or value == "" or value == []:
            return
        options_list = list(options or [])
        if kind == "multiselect":
            value = [str(item) for item in value] if isinstance(value, (list, tuple)) else [str(value)]
            for item in value:
                if item not in options_list:
                    options_list.append(item)
        elif kind == "lines":
            value = [str(item) for item in value] if isinstance(value, (list, tuple)) else [str(value)]
        else:
            value = str(value)
            if kind == "select" and value not in options_list:
                options_list.append(value)
        fields.append(
            {
                "key": key,
                "field": key,
                "label": FIX_FIELD_LABELS.get(key, key),
                "kind": kind,
                "value": value,
                "options": options_list,
                "auto": True,
                "is_existing": True,
                "requires_confirmation": False,
                "pending_missing_evidence": False,
                "finding_code": "",
                "origin": "existing",
                "origin_label": FIX_ORIGIN_LABELS["existing"],
                "note": "Valor actual existente; si lo cambias se reemplazará.",
                "candidates": [],
                "category": "existing",
                "content_kind": "",
                "editable_value": False,
                "confirm_label": "",
            }
        )

    add("dc:title", metadata.get("title"))
    add("dc:language", metadata.get("language"))
    add("dc:creator", metadata.get("creators") or [], kind="lines")
    add("dc:publisher", metadata.get("publisher"))
    add("dc:date", metadata.get("date"))
    add("dc:description", metadata.get("description"), kind="textarea")
    add("dc:rights", metadata.get("rights"))
    add(
        "schema:accessMode",
        claims.get("access_modes") or [],
        kind="multiselect",
        options=list(ACCESS_MODES),
    )
    sufficient = claims.get("access_mode_sufficient") or []
    add(
        "schema:accessModeSufficient",
        sufficient[0] if isinstance(sufficient, (list, tuple)) and sufficient else sufficient,
        kind="select",
        options=_FIX_SELECT_FIELDS["schema:accessModeSufficient"],
    )
    add(
        "schema:accessibilityFeature",
        claims.get("accessibility_features") or [],
        kind="multiselect",
        options=sorted(ACCESSIBILITY_FEATURES),
    )
    add(
        "schema:accessibilityHazard",
        claims.get("hazards") or [],
        kind="multiselect",
        options=list(HAZARD_VALUES),
    )
    add("schema:accessibilitySummary", claims.get("summary"), kind="textarea")
    conforms_to = claims.get("conforms_to") or []
    add(
        "dcterms:conformsTo",
        conforms_to[0] if isinstance(conforms_to, (list, tuple)) and conforms_to else conforms_to,
    )
    add("pageBreakSource", claims.get("page_break_source"))
    return fields


def build_metadata_fix_view(
    proposal_data: dict[str, Any], *, edit_existing: bool = False
) -> dict[str, Any]:
    """Convierte las propuestas de ``epub_fix`` en formulario y avisos puros."""
    proposal_data = proposal_data or {}
    if proposal_data.get("blocked"):
        return {
            "blocked": True,
            "reason": str(proposal_data.get("reason") or "Corrección no disponible."),
            "fields": [],
            "optional_fields": list(FIX_OPTIONAL_FIELDS),
            "pending": [],
            "existing_rows": [],
            "has_form": False,
            "edit_existing": False,
        }

    fields: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for proposal in proposal_data.get("proposals") or []:
        descriptor = _fix_field_descriptor(proposal)
        if descriptor["key"]:
            fields.append(descriptor)
            seen_keys.add(descriptor["key"])

    if edit_existing:
        fields.extend(_existing_metadata_fields(proposal_data, seen_keys))

    pending_conflicts: list[dict[str, Any]] = []
    for item in proposal_data.get("pending") or []:
        key = str(item.get("key") or item.get("field") or "")
        if item.get("kind") == "missing_evidence" and key and key not in seen_keys:
            fields.append(
                {
                    "key": key,
                    "field": key,
                    "label": FIX_FIELD_LABELS.get(key, key),
                    "kind": "text",
                    "value": "",
                    "options": [],
                    "auto": False,
                    "requires_confirmation": False,
                    "pending_missing_evidence": True,
                    "finding_code": str(item.get("finding_code") or ""),
                    "origin": "",
                    "origin_label": "sin evidencia",
                    "note": str(item.get("message") or ""),
                    "candidates": [],
                    "category": "metadata",
                    "content_kind": "",
                    "editable_value": False,
                    "confirm_label": "",
                    "is_existing": False,
                    "preview_diff": "",
                }
            )
            seen_keys.add(key)
            continue
        pending_conflicts.append(
            {
                "key": key,
                "field": str(item.get("field") or key),
                "finding_code": str(item.get("finding_code") or "manual"),
                "kind": str(item.get("kind") or "decision"),
                "message": str(item.get("message") or "Requiere revisión manual."),
                "options": [str(option) for option in item.get("options") or []],
            }
        )

    metadata = proposal_data.get("metadata") or {}
    existing_rows = [
        {"Campo": "Título", "Valor actual": metadata.get("title") or "—"},
        {"Campo": "Idioma", "Valor actual": metadata.get("language") or "—"},
        {"Campo": "Identificador", "Valor actual": metadata.get("identifier") or "—"},
        {"Campo": "Modificado", "Valor actual": metadata.get("modified") or "—"},
        {
            "Campo": "Autoría",
            "Valor actual": ", ".join(metadata.get("creators") or []) or "—",
        },
        {"Campo": "Editorial", "Valor actual": metadata.get("publisher") or "—"},
    ]
    order = {
        "dc:creator": "creators",
        "dc:publisher": "publisher",
        "dc:date": "date",
        "dc:description": "description",
        "dc:rights": "rights",
    }
    optional_fields = []
    for item in FIX_OPTIONAL_FIELDS:
        existing_value = metadata.get(order.get(item["key"], "")) if item["key"] in order else None
        if existing_value:
            continue
        optional_fields.append(dict(item))
    return {
        "blocked": False,
        "reason": "",
        "fields": fields,
        "optional_fields": optional_fields,
        "pending": pending_conflicts,
        "existing_rows": existing_rows,
        "has_form": bool(fields) or bool(proposal_data.get("pending")),
        "input": proposal_data.get("input") or {},
        "edit_existing": edit_existing,
    }


def _normalize_fix_value(value: Any, kind: str) -> Any:
    if kind == "multiselect":
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value]
        if value is None or str(value).strip() == "":
            return []
        return [str(value)]
    if kind == "lines":
        if isinstance(value, (list, tuple, set)):
            items = [str(item) for item in value]
        else:
            items = str(value if value is not None else "").splitlines()
        return [item.strip() for item in items if item.strip()]
    return str(value if value is not None else "").strip()


def build_fix_payload(
    fields: list[dict[str, Any]],
    values: dict[str, Any],
    *,
    confirmed_keys: set[str] | list[str] | tuple[str, ...] | None = None,
    decorative_keys: set[str] | list[str] | tuple[str, ...] | None = None,
    optional_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Traduce el estado del formulario a ``overrides``/``confirmed`` del servicio."""
    confirmed_set = {str(item) for item in (confirmed_keys or [])}
    decorative_set = {str(item) for item in (decorative_keys or [])}
    overrides: dict[str, Any] = {}
    confirmed: list[str] = []
    replace_fields: list[str] = []

    for descriptor in fields or []:
        key = str(descriptor.get("key") or "")
        if not key:
            continue
        kind = str(descriptor.get("kind") or "text")
        if kind == "image_alt":
            default = _normalize_fix_value(descriptor.get("value"), "text")
            current = _normalize_fix_value(values.get(key), "text")
            is_existing = bool(descriptor.get("is_existing"))
            if key in decorative_set:
                if is_existing and default == "":
                    continue
                overrides[key] = ""
            elif current and (not is_existing or current != default):
                overrides[key] = current
            continue
        if kind == "readonly":
            if bool(descriptor.get("requires_confirmation")) and key in confirmed_set:
                confirmed.append(key)
            continue
        default = _normalize_fix_value(descriptor.get("value"), kind)
        current = _normalize_fix_value(values.get(key), kind)
        auto = bool(descriptor.get("auto"))
        missing_evidence = bool(descriptor.get("pending_missing_evidence"))

        if missing_evidence:
            if current not in ("", []):
                overrides[key] = current
            continue
        if not auto:
            if key not in confirmed_set:
                continue
            confirmed.append(key)
        if current != default:
            overrides[key] = current
            if descriptor.get("is_existing"):
                replace_fields.append(key)

    repeatable = {"dc:creator", "dc:contributor", "dc:subject"}
    for key, raw in (optional_values or {}).items():
        if raw is None:
            continue
        if key in repeatable:
            if isinstance(raw, (list, tuple)):
                items = [str(item).strip() for item in raw]
            else:
                items = [line.strip() for line in str(raw).splitlines()]
            items = [item for item in items if item]
            if items:
                overrides[key] = items
        else:
            text = str(raw).strip()
            if text:
                overrides[key] = text
    return {
        "overrides": overrides,
        "confirmed": sorted(set(confirmed)),
        "replace_fields": sorted(set(replace_fields)),
    }


def build_fix_result_view(fix_report: dict[str, Any]) -> dict[str, Any]:
    """Resumen legible del informe ``epub_fix/1`` para la UI."""
    report = fix_report or {}
    summary = report.get("summary") or {}
    changes = list(report.get("changes") or [])
    pending = list(report.get("pending") or [])
    changed = bool(report.get("changed"))
    if changed:
        summary_text = (
            "Se aplicaron %d cambio(s) de metadatos; quedan %d decisión(es) "
            "pendiente(s)." % (len(changes), len(pending))
        )
    else:
        summary_text = (
            "No hay cambios de metadatos que aplicar; quedan %d decisión(es) "
            "pendiente(s)." % len(pending)
        )

    def fmt(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return ", ".join(str(item) for item in value) or "—"
        if value is None or str(value).strip() == "":
            return "—"
        return str(value)

    change_rows = [
        {
            "Campo": item.get("field") or "",
            "Archivo": item.get("file") or "—",
            "Acción": item.get("action") or "",
            "Antes": fmt(item.get("before")),
            "Después": fmt(item.get("after")),
            "Motivo": item.get("note") or item.get("finding_code") or "",
            "Origen": FIX_ORIGIN_LABELS.get(
                str(item.get("origin") or ""), str(item.get("origin") or "")
            ),
        }
        for item in changes
    ]
    pending_rows = [
        {
            "Campo": item.get("field") or item.get("key") or "",
            "Hallazgo": item.get("finding_code") or "manual",
            "Mensaje": item.get("message") or "Requiere confirmación.",
            "Opciones": ", ".join(str(option) for option in item.get("options") or []),
        }
        for item in pending
    ]
    verification = report.get("verification") or {}
    if verification:
        v_summary = verification.get("summary") or {}
        resolved = verification.get("resolved_codes") or []
        verification_text = (
            "Reauditoría: estado %s · %d bloqueante(s)/error(es) · %d aviso(s). "
            "Códigos resueltos: %s."
            % (
                verification.get("status") or "—",
                int(v_summary.get("blockers", 0)) + int(v_summary.get("errors", 0)),
                int(v_summary.get("warnings", 0)),
                ", ".join(resolved) if resolved else "ninguno",
            )
        )
    else:
        verification_text = "Sin verificación posterior (no hubo cambios)."
    output = report.get("output") or {}
    return {
        "changed": changed,
        "summary": summary,
        "summary_text": summary_text,
        "change_rows": change_rows,
        "pending_rows": pending_rows,
        "verification": verification,
        "verification_text": verification_text,
        "output_name": output.get("name") or "",
        "status": report.get("status") or ("ok" if changed else "unchanged"),
    }
