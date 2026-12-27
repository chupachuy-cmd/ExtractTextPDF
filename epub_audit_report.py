"""Informe de auditoría de un EPUB existente (JSON y Markdown)."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from epub_acronyms_fix import build_acronym_inventory
from epub_audit_loader import LoadedEpub
from epub_audit_rules import allowed_manual_checks
from epub_language_fix import build_language_matrix

SCHEMA = "epub_audit/1"
_SEVERITY_ORDER = {"blocker": 0, "error": 1, "warning": 2, "info": 3, "manual": 4}


def _has_finding(
    findings: list[dict[str, Any]],
    codes: set[str] | tuple[str, ...],
    severities: tuple[str, ...] = ("blocker", "error"),
) -> bool:
    wanted = set(codes)
    return any(
        item.get("code") in wanted and item.get("severity") in severities
        for item in findings
    )


def build_checklist(
    inventory: dict[str, Any],
    findings: list[dict[str, Any]],
    *,
    encrypted: bool = False,
    drm: bool = False,
) -> list[dict[str, str]]:
    """Matriz «tiene / le falta / parcial / no verificable / no aplica»."""
    metadata = inventory.get("metadata") or {}
    claims = inventory.get("claims") or {}
    nav = inventory.get("navigation") or {}
    content = inventory.get("content") or {}
    package = inventory.get("package") or {}
    items: list[dict[str, str]] = []

    def add(item_id: str, label: str, status: str, detail: str) -> None:
        items.append(
            {"id": item_id, "label": label, "status": status, "detail": detail}
        )

    # Metadatos de descubrimiento de accesibilidad.
    discovery_present = sum(
        1
        for value in (
            claims.get("access_modes"),
            claims.get("accessibility_features"),
            claims.get("hazards"),
            claims.get("summary"),
        )
        if value
    )
    if discovery_present == 4:
        discovery_status = "presente"
    elif discovery_present == 0:
        discovery_status = "ausente"
    else:
        discovery_status = "parcial"
    conformance = ", ".join(claims.get("conforms_to") or []) or "sin declarar"
    add(
        "discovery_metadata",
        "Metadatos de descubrimiento de accesibilidad",
        discovery_status,
        "Presentes %d/4 (accessMode, accessibilityFeature, accessibilityHazard, accessibilitySummary); conformidad: %s."
        % (discovery_present, conformance),
    )

    # Metadatos básicos.
    basic_present = sum(
        1
        for value in (
            metadata.get("title"),
            metadata.get("language"),
            metadata.get("identifier"),
        )
        if value
    )
    basic_status = (
        "presente" if basic_present == 3 else "ausente" if basic_present == 0 else "parcial"
    )
    add(
        "basic_metadata",
        "Metadatos básicos (título, idioma, identificador)",
        basic_status,
        "Título: %s · Idioma: %s · Identificador: %s."
        % (
            metadata.get("title") or "—",
            metadata.get("language") or "—",
            metadata.get("identifier") or "—",
        ),
    )

    # Navegación.
    add(
        "toc",
        "Tabla de contenidos navegable",
        "presente" if nav.get("toc") else "ausente",
        "Origen: %s · %d entrada(s)."
        % (nav.get("toc_source") or "ninguno", int(nav.get("toc_entries") or 0)),
    )
    add(
        "landmarks",
        "Landmarks de navegación",
        "presente" if nav.get("landmarks") else "ausente",
        "nav landmarks %s." % ("presente" if nav.get("landmarks") else "no encontrado"),
    )
    page_list = bool(nav.get("page_list"))
    pagebreaks = int(content.get("pagebreaks") or 0)
    if page_list and pagebreaks > 0:
        page_status = "presente"
    elif page_list or pagebreaks:
        page_status = "parcial"
    else:
        page_status = "ausente"
    add(
        "page_list",
        "Navegación por lista de páginas / paginación impresa",
        page_status,
        "page-list: %s (%d enlaces) · saltos de página: %d."
        % ("sí" if page_list else "no", int(nav.get("page_list_entries") or 0), pagebreaks),
    )

    # Orden de lectura.
    spine_count = int(inventory.get("spine_count") or 0)
    if spine_count > 0 and not _has_finding(findings, {"MANIFEST_SPINE"}):
        spine_status = "presente"
    elif spine_count > 0:
        spine_status = "parcial"
    else:
        spine_status = "ausente"
    add(
        "reading_order",
        "Orden de lectura (spine)",
        spine_status,
        "%d documento(s) en el spine, %d lineal(es)."
        % (spine_count, int(inventory.get("linear_documents") or 0)),
    )

    # Idioma.
    if not metadata.get("language"):
        lang_status = "ausente"
    elif _has_finding(findings, {"LANGUAGE_TAGGING"}, ("blocker", "error", "warning")):
        lang_status = "parcial"
    else:
        lang_status = "presente"
    add(
        "language",
        "Idioma declarado y etiquetado de partes",
        lang_status,
        "Idioma principal: %s · partes etiquetadas: %d."
        % (metadata.get("language") or "—", sum((content.get("lang_parts") or {}).values())),
    )

    # Encabezados.
    headings_total = sum((content.get("headings") or {}).values())
    if int(content.get("documents") or 0) == 0:
        heading_status = "no_aplica"
    elif _has_finding(findings, {"HEADING_STRUCTURE"}, ("blocker", "error")):
        heading_status = "parcial"
    elif headings_total > 0:
        heading_status = "presente"
    else:
        heading_status = "ausente"
    add(
        "headings",
        "Estructura de encabezados",
        heading_status,
        "%d encabezado(s) en %d documento(s)."
        % (headings_total, int(content.get("documents") or 0)),
    )

    # Imágenes y texto alternativo.
    images = int(content.get("images") or 0)
    missing_alt = int(content.get("images_missing_alt") or 0)
    if images == 0:
        alt_status = "no_aplica"
        alt_detail = "El EPUB no contiene elementos <img>."
    elif missing_alt == 0:
        alt_status = "presente"
        alt_detail = "%d imagen(es); todas con atributo alt (%d con texto, %d decorativas)." % (
            images,
            int(content.get("images_with_alt") or 0),
            int(content.get("images_empty_alt") or 0),
        )
    elif missing_alt < images:
        alt_status = "parcial"
        alt_detail = "%d de %d imagen(es) sin atributo alt." % (missing_alt, images)
    else:
        alt_status = "ausente"
        alt_detail = "Ninguna de las %d imagen(es) tiene atributo alt." % images
    add("images_alt", "Texto alternativo en imágenes", alt_status, alt_detail)

    # Tablas.
    tables = int(content.get("tables") or 0)
    if tables == 0:
        table_status = "no_aplica"
        table_detail = "Sin tablas."
    elif _has_finding(findings, {"TABLE_ACCESSIBILITY"}, ("blocker", "error")):
        table_status = "parcial"
        table_detail = "%d tabla(s); %d con caption y %d con th." % (
            tables,
            int(content.get("tables_with_caption") or 0),
            int(content.get("tables_with_th") or 0),
        )
    else:
        table_status = "presente"
        table_detail = "%d tabla(s); %d con caption y %d con th." % (
            tables,
            int(content.get("tables_with_caption") or 0),
            int(content.get("tables_with_th") or 0),
        )
    add("tables", "Tablas accesibles", table_status, table_detail)

    # MathML.
    math_count = int(content.get("math") or 0)
    claims_math = "mathml" in {
        value.lower() for value in claims.get("accessibility_features") or []
    }
    if math_count == 0 and not claims_math:
        math_status = "no_aplica"
        math_detail = "Sin contenido MathML."
    elif math_count > 0 and not _has_finding(
        findings, {"MATHML_STRUCTURE"}, ("blocker", "error")
    ):
        math_status = "presente"
        math_detail = "%d elemento(s) MathML." % math_count
    elif math_count == 0 and claims_math:
        math_status = "ausente"
        math_detail = "Se declara MathML pero no hay contenido MathML."
    else:
        math_status = "parcial"
        math_detail = "%d elemento(s) MathML con incidencias." % math_count
    add("mathml", "Matemáticas accesibles (MathML)", math_status, math_detail)

    # Enlaces.
    links_total = int(content.get("links_total") or 0)
    if links_total == 0:
        link_status = "no_aplica"
        link_detail = "Sin enlaces."
    elif _has_finding(findings, {"LINK_PURPOSE"}, ("blocker", "error")):
        link_status = "parcial"
        link_detail = "%d enlace(s) con incidencias de propósito/nombre." % links_total
    else:
        link_status = "presente"
        link_detail = "%d enlace(s) (%d internos, %d externos)." % (
            links_total,
            int(content.get("links_internal") or 0),
            int(content.get("links_external") or 0),
        )
    add("links", "Enlaces con propósito claro", link_status, link_detail)

    # ARIA.
    roles_total = sum((content.get("aria_roles") or {}).values())
    if roles_total > 0:
        aria_status = "presente"
        aria_detail = "%d rol(es) ARIA/DPUB-ARIA." % roles_total
    elif _has_finding(findings, {"ARIA_VALIDATION"}, ("blocker", "error", "warning")):
        aria_status = "parcial"
        aria_detail = "Sin roles ARIA válidos; hay incidencias ARIA."
    else:
        aria_status = "no_aplica"
        aria_detail = "No se encontraron roles ARIA."
    add("aria", "Roles ARIA / DPUB-ARIA", aria_status, aria_detail)

    # Semántica EPUB.
    epub_types_total = sum((content.get("epub_types") or {}).values())
    if epub_types_total > 0 and not _has_finding(
        findings, {"EPUB_SEMANTICS"}, ("blocker", "error")
    ):
        sem_status = "presente"
        sem_detail = "%d marca(s) epub:type." % epub_types_total
    elif epub_types_total > 0:
        sem_status = "parcial"
        sem_detail = "%d marca(s) epub:type con incidencias." % epub_types_total
    else:
        sem_status = "no_aplica"
        sem_detail = "Sin marcas epub:type."
    add("epub_semantics", "Semántica estructural EPUB (epub:type)", sem_status, sem_detail)

    # Glosario / siglas.
    abbr_count = int(content.get("abbr") or 0)
    add(
        "glossary",
        "Abreviaturas y glosario",
        "presente" if abbr_count > 0 else "no_aplica",
        "%d marca(s) <abbr>." % abbr_count,
    )

    # Cifrado / DRM.
    if claims.get("rendition_layout") == "pre-paginated" or package.get("layout") == "fixed":
        layout_detail = "Layout fijo (pre-paginated)."
    else:
        layout_detail = "Layout reflowable."
    if drm:
        drm_status = "ausente"
        drm_detail = "Se detectó DRM; %s" % layout_detail.lower()
    elif encrypted:
        drm_status = "parcial"
        drm_detail = "Recursos cifrados/ofuscados; %s" % layout_detail.lower()
    else:
        drm_status = "presente"
        drm_detail = "Sin cifrado detectado; %s" % layout_detail.lower()
    add("drm", "Libre de DRM/cifrado", drm_status, drm_detail)

    # Revisión manual.
    manual_checks = allowed_manual_checks()
    add(
        "manual_review",
        "Revisión manual (contraste, lector de pantalla, reflow…)",
        "no_verificable",
        "%d comprobación(es) pendientes de revisión humana." % len(manual_checks),
    )
    return items


def build_audit_report(
    loaded: LoadedEpub,
    inventory: dict[str, Any],
    findings: list[dict[str, Any]],
    *,
    epubcheck: dict[str, Any] | None = None,
    ace: dict[str, Any] | None = None,
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Construye el informe serializable de auditoría."""
    ordered = sorted(
        findings,
        key=lambda item: (
            _SEVERITY_ORDER.get(item.get("severity", "info"), 99),
            item.get("code", ""),
            item.get("file", ""),
        ),
    )
    counts = Counter(item.get("severity", "info") for item in ordered)
    manual_checks = allowed_manual_checks()
    if counts.get("blocker") or counts.get("error"):
        status = "errors"
    elif counts.get("warning"):
        status = "warnings"
    else:
        status = "ok"
    checklist = build_checklist(
        inventory,
        ordered,
        encrypted=loaded.encrypted,
        drm=loaded.drm_detected,
    )
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": status,
        "input": {
            "name": loaded.source_name,
            "kind": loaded.source_kind,
            "size_bytes": loaded.size,
            "sha256": loaded.sha256,
        },
        "container": {
            "version": loaded.version,
            "opf": loaded.opf_rel,
            "encrypted": loaded.encrypted,
            "drm_detected": loaded.drm_detected,
            "encryption_entries": loaded.encryption_entries,
            "notes": loaded.notes,
        },
        "inventory": inventory,
        "languages": build_language_matrix(loaded, inventory),
        "acronyms": build_acronym_inventory(loaded, inventory),
        "summary": {
            "blockers": counts.get("blocker", 0),
            "errors": counts.get("error", 0),
            "warnings": counts.get("warning", 0),
            "infos": counts.get("info", 0),
            "total_findings": len(ordered),
            "manual_checks": len(manual_checks),
            "checklist_counts": dict(
                Counter(item["status"] for item in checklist)
            ),
        },
        "checklist": checklist,
        "findings": ordered,
        "manual_checks": manual_checks,
        "epubcheck": epubcheck,
        "ace": ace,
        "limitations": list(limitations or []),
    }


def audit_findings_to_csv(report: dict[str, Any]) -> str:
    """Exporta los hallazgos de auditoría en CSV (UTF-8, una fila por hallazgo)."""
    findings = list((report or {}).get("findings") or [])
    columns = [
        "Severidad",
        "Código",
        "Criterio",
        "Archivo",
        "Ubicación",
        "Fuente",
        "Categoría",
        "Mensaje",
        "Evidencia",
        "Sugerencia",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for item in findings:
        evidence = item.get("evidence")
        if isinstance(evidence, (dict, list)):
            evidence = json.dumps(evidence, ensure_ascii=False)
        writer.writerow(
            {
                "Severidad": item.get("severity") or "",
                "Código": item.get("code") or "",
                "Criterio": item.get("criterion") or "",
                "Archivo": item.get("file") or "",
                "Ubicación": item.get("location") or "",
                "Fuente": item.get("source") or "",
                "Categoría": item.get("category") or "",
                "Mensaje": item.get("message") or "",
                "Evidencia": evidence or "",
                "Sugerencia": item.get("fix_hint") or "",
            }
        )
    return buffer.getvalue()


def audit_checklist_to_csv(report: dict[str, Any]) -> str:
    """Exporta la checklist de auditoría en CSV (una fila por capacidad)."""
    columns = ["ID", "Capacidad", "Estado", "Detalle"]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for item in (report or {}).get("checklist") or []:
        writer.writerow(
            {
                "ID": item.get("id") or "",
                "Capacidad": item.get("label") or "",
                "Estado": item.get("status") or "",
                "Detalle": item.get("detail") or "",
            }
        )
    return buffer.getvalue()


def _md_escape(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def audit_report_to_markdown(report: dict[str, Any]) -> str:
    """Informe legible en Markdown."""
    book = report.get("input") or {}
    container = report.get("container") or {}
    inventory = report.get("inventory") or {}
    summary = report.get("summary") or {}
    package = inventory.get("package") or {}
    metadata = inventory.get("metadata") or {}
    content = inventory.get("content") or {}
    nav = inventory.get("navigation") or {}

    lines = [
        "# Auditoría de EPUB · %s" % (book.get("name") or "Obra"),
        "",
        "- **Estado:** %s" % (report.get("status") or "—"),
        "- **Versión declarada:** %s" % (container.get("version") or "desconocida"),
        "- **Layout:** %s" % (package.get("layout") or "—"),
        "- **Cifrado / DRM:** %s"
        % ("sí" if container.get("encrypted") else "no")
        + (" · DRM detectado" if container.get("drm_detected") else ""),
        "- **OPF:** %s" % (container.get("opf") or "—"),
        "- **Tamaño:** %s bytes" % (book.get("size_bytes") or 0),
        "- **SHA-256:** `%s`" % (book.get("sha256") or "—"),
        "- **Generado:** %s" % (report.get("generated_at") or "—"),
        "",
        "## Resumen",
        "",
        "- Bloqueantes: %d · Errores: %d · Advertencias: %d · Avisos: %d"
        % (
            summary.get("blockers", 0),
            summary.get("errors", 0),
            summary.get("warnings", 0),
            summary.get("infos", 0),
        ),
        "- Comprobaciones manuales pendientes: %d" % summary.get("manual_checks", 0),
        "- Checklist: "
        + ", ".join(
            "%s: %d" % (key, value)
            for key, value in sorted((summary.get("checklist_counts") or {}).items())
        ),
        "",
        "## Ficha del libro",
        "",
        "- **Título:** %s" % (metadata.get("title") or "—"),
        "- **Autores:** %s" % (", ".join(metadata.get("creators") or []) or "—"),
        "- **Idioma:** %s" % (metadata.get("language") or "—"),
        "- **Identificador:** %s" % (metadata.get("identifier") or "—"),
        "- **Editorial:** %s" % (metadata.get("publisher") or "—"),
        "- **Fecha:** %s" % (metadata.get("date") or "—"),
        "- **Spine:** %d documento(s) · **XHTML:** %d · **Imágenes:** %d · **Tablas:** %d · **MathML:** %d"
        % (
            inventory.get("spine_count", 0),
            content.get("documents", 0),
            content.get("images", 0),
            content.get("tables", 0),
            content.get("math", 0),
        ),
        "- **Navegación:** toc=%s (%d) · landmarks=%s · page-list=%s (%d)"
        % (
            "sí" if nav.get("toc") else "no",
            nav.get("toc_entries", 0),
            "sí" if nav.get("landmarks") else "no",
            "sí" if nav.get("page_list") else "no",
            nav.get("page_list_entries", 0),
        ),
        "",
        "### Metadatos declarados de accesibilidad",
        "",
    ]
    claims = inventory.get("claims") or {}
    lines += [
        "- **accessMode:** %s" % (", ".join(claims.get("access_modes") or []) or "—"),
        "- **accessModeSufficient:** %s"
        % (", ".join(claims.get("access_mode_sufficient") or []) or "—"),
        "- **accessibilityFeature:** %s"
        % (", ".join(claims.get("accessibility_features") or []) or "—"),
        "- **accessibilityHazard:** %s" % (", ".join(claims.get("hazards") or []) or "—"),
        "- **conformsTo:** %s" % (", ".join(claims.get("conforms_to") or []) or "—"),
        "- **Resumen:** %s" % (claims.get("summary") or "—"),
        "",
        "## Checklist: qué tiene y qué le falta",
        "",
        "| Capacidad | Estado | Detalle |",
        "| --- | --- | --- |",
    ]
    for item in report.get("checklist") or []:
        lines.append(
            "| %s | %s | %s |"
            % (
                _md_escape(item.get("label") or ""),
                _md_escape(item.get("status") or ""),
                _md_escape(item.get("detail") or ""),
            )
        )

    languages = report.get("languages") or {}
    if languages:
        lang_summary = languages.get("summary") or {}
        lines += [
            "",
            "## Idiomas por documento",
            "",
            "- **dc:language:** %s · **package xml:lang:** %s (%s)"
            % (
                languages.get("dc_language") or "—",
                languages.get("package_xml_lang") or "—",
                languages.get("package_status") or "—",
            ),
            "- **Documentos:** %d coherente(s), %d parcial(es), %d ausente(s), %d incoherente(s)"
            % (
                lang_summary.get("coherente", 0),
                lang_summary.get("parcial", 0),
                lang_summary.get("ausente", 0),
                lang_summary.get("incoherente", 0),
            ),
            "",
            "| Documento | html lang | html xml:lang | body xml:lang | Estado |",
            "| --- | --- | --- | --- | --- |",
        ]
        for row in languages.get("documents") or []:
            lines.append(
                "| %s | %s | %s | %s | %s |"
                % (
                    _md_escape(row.get("href") or row.get("document") or ""),
                    _md_escape(row.get("html_lang") or "—"),
                    _md_escape(row.get("html_xml_lang") or "—"),
                    _md_escape(row.get("body_xml_lang") or "—"),
                    _md_escape(row.get("status") or ""),
                )
            )

    acronyms = report.get("acronyms") or {}
    acronym_rows = acronyms.get("candidates") or []
    if acronym_rows:
        acr_summary = acronyms.get("summary") or {}
        lines += [
            "",
            "## Siglas y abreviaturas",
            "",
            "- **Libro:** %s · candidatos: %d · aprobadas: %d · propuestas: %d · candidatas: %d"
            % (
                acronyms.get("book_slug") or "—",
                acr_summary.get("candidates", 0),
                acr_summary.get("approved", 0),
                acr_summary.get("proposed", 0),
                acr_summary.get("candidate", 0),
            ),
            "",
            "| Sigla | Apariciones | Estado | Expansión |",
            "| --- | --- | --- | --- |",
        ]
        for row in acronym_rows[:40]:
            lines.append(
                "| %s | %s | %s | %s |"
                % (
                    _md_escape(row.get("acronym") or ""),
                    row.get("count", 0),
                    _md_escape(row.get("status") or ""),
                    _md_escape(row.get("expansion") or "—"),
                )
            )

    lines += ["", "## Hallazgos", ""]
    findings = report.get("findings") or []
    if not findings:
        lines.append("- Sin hallazgos automáticos.")
    else:
        lines += [
            "| Severidad | Código | Criterio | Archivo | Mensaje | Sugerencia |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for item in findings:
            lines.append(
                "| %s | %s | %s | %s | %s | %s |"
                % (
                    _md_escape(item.get("severity") or ""),
                    _md_escape(item.get("code") or ""),
                    _md_escape(item.get("criterion") or ""),
                    _md_escape(item.get("file") or "—"),
                    _md_escape(item.get("message") or ""),
                    _md_escape(item.get("fix_hint") or ""),
                )
            )

    lines += ["", "## Revisión manual pendiente", ""]
    for check in report.get("manual_checks") or []:
        lines.append(
            "- [ ] **%s** (%s) — %s"
            % (check.get("label"), check.get("criterion"), check.get("note"))
        )

    manual_review = report.get("manual_review") or {}
    review_items = manual_review.get("items") or []
    if review_items:
        lines += [
            "",
            "## Registro de revisión manual",
            "",
            "| Comprobación | Criterio | Estado | Nota |",
            "| --- | --- | --- | --- |",
        ]
        for item in review_items:
            lines.append(
                "| %s | %s | %s | %s |"
                % (
                    _md_escape(item.get("Comprobación") or ""),
                    _md_escape(item.get("Criterio") or ""),
                    _md_escape(item.get("Estado") or ""),
                    _md_escape(item.get("Nota") or ""),
                )
            )
        review_summary = manual_review.get("summary") or {}
        lines.append("")
        lines.append(
            "- Resumen: %s pendiente(s), %s conforme(s), %s no conforme(s), "
            "%s no aplica."
            % (
                review_summary.get("pendientes", 0),
                review_summary.get("conformes", 0),
                review_summary.get("no_conformes", 0),
                review_summary.get("no_aplica", 0),
            )
        )

    check = report.get("epubcheck")
    if check is not None:
        lines += ["", "## EPUBCheck", ""]
        if not check.get("available"):
            lines.append("- No disponible: %s" % (check.get("output") or "—"))
        elif check.get("ok"):
            lines.append("- Sin errores (código 0).")
        else:
            lines.append("- Con problemas (código %s)." % check.get("returncode"))

    ace = report.get("ace")
    if ace is not None:
        lines += ["", "## Ace by DAISY", ""]
        counts = ace.get("counts") or {}
        total = int(counts.get("total", len(ace.get("violations") or [])))
        if ace.get("version"):
            lines.append("- **Versión:** %s" % ace.get("version"))
        if not ace.get("available"):
            lines.append("- No disponible: %s" % (ace.get("output") or "—"))
        elif ace.get("returncode") not in (0, None):
            lines.append(
                "- Ejecución con errores (código %s)." % ace.get("returncode")
            )
        elif total == 0:
            lines.append("- Sin violaciones automáticas detectadas (código 0).")
        else:
            lines.append(
                "- %d violación(es): %d crítica(s), %d grave(s), %d moderada(s), %d menor(es)."
                % (
                    total,
                    int(counts.get("critical", 0)),
                    int(counts.get("serious", 0)),
                    int(counts.get("moderate", 0)),
                    int(counts.get("minor", 0)),
                )
            )
        rules = ace.get("rules") or []
        if rules:
            lines += [
                "",
                "| Regla | Impacto | Casos |",
                "| --- | --- | --- |",
            ]
            for rule in rules:
                lines.append(
                    "| %s | %s | %s |"
                    % (
                        _md_escape(rule.get("rule") or ""),
                        _md_escape(rule.get("impact") or ""),
                        int(rule.get("count") or 0),
                    )
                )
        if total:
            lines += [
                "",
                "> Los hallazgos de Ace se incluyen en la tabla de hallazgos con códigos `ACE_*`.",
            ]

    limitations = report.get("limitations") or []
    if limitations:
        lines += ["", "## Limitaciones de la auditoría", ""]
        for limitation in limitations:
            lines.append("- %s" % limitation)

    lines += [
        "",
        "> Informe automático de auditoría. No modifica el EPUB y no sustituye la",
        "> revisión manual ni la certificación de accesibilidad.",
        "",
    ]
    return "\n".join(lines)
