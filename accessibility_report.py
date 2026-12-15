"""Informe serializable de accesibilidad para el flujo PDF → EPUB.

No ejecuta validadores por sí mismo: agrupa y resume los resultados que ya
produjeron `html_contract`, `a11y_validate`, `aria_validate`,
`epub_spec_validate`, `epub_validate` y EPUBCheck. Se puede descargar como
JSON o Markdown desde la interfaz.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any


def _issue_dict(issue: Any) -> dict[str, str]:
    if isinstance(issue, dict):
        return {
            "level": str(issue.get("level") or ""),
            "message": str(issue.get("message") or ""),
            "file": str(issue.get("file") or ""),
        }
    return {
        "level": str(getattr(issue, "level", "") or ""),
        "message": str(getattr(issue, "message", "") or ""),
        "file": str(getattr(issue, "file", "") or ""),
    }


def summarize_issues(issues) -> dict[str, Any]:
    rows = [_issue_dict(issue) for issue in issues or []]
    counts = Counter(row["level"] or "info" for row in rows)
    return {
        "errors": counts.get("error", 0),
        "warnings": counts.get("warning", 0),
        "infos": counts.get("info", 0),
        "total": len(rows),
        "issues": rows,
    }


def _epubcheck_dict(result: Any) -> dict[str, Any] | None:
    if result is None:
        return None
    if isinstance(result, dict):
        return {
            "available": bool(result.get("available")),
            "ok": bool(result.get("ok")),
            "returncode": result.get("returncode"),
            "output": str(result.get("output") or ""),
            "command": str(result.get("command") or ""),
        }
    return {
        "available": bool(getattr(result, "available", False)),
        "ok": bool(getattr(result, "ok", False)),
        "returncode": getattr(result, "returncode", None),
        "output": str(getattr(result, "output", "") or ""),
        "command": str(getattr(result, "command", "") or ""),
    }


def build_report(
    *,
    title: str,
    source_filename: str,
    language: str,
    epub_name: str,
    documents: int,
    images: int,
    issues,
    validation,
    epubcheck=None,
    acronyms: dict | None = None,
    languages: dict | None = None,
    html_validation=None,
    metadata: dict | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Construye el diccionario del informe de accesibilidad."""
    validation_summary = summarize_issues(validation)
    build_summary = summarize_issues(issues)
    html_summary = summarize_issues(html_validation) if html_validation is not None else None
    check = _epubcheck_dict(epubcheck)

    # El estado final refleja el EPUB entregable. La carpeta HTML intermedia
    # tiene su propio resumen en `html_validation` (puede contener incidencias
    # que el conversor ya corrige al generar el XHTML, como IDs duplicados).
    errors = validation_summary["errors"] + build_summary["errors"]
    warnings = validation_summary["warnings"] + build_summary["warnings"]

    if check is not None and check.get("available") and not check.get("ok"):
        errors += 1
    if errors:
        status = "errors"
    elif warnings:
        status = "warnings"
    elif check is not None and not check.get("available"):
        status = "validated_without_epubcheck"
    else:
        status = "ok"

    return {
        "schema": "makerhtmlcaps.accessibility_report/1",
        "generated_at": generated_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": status,
        "book": {
            "title": title,
            "source": source_filename,
            "language": language,
            "epub_name": epub_name,
            "documents": documents,
            "images": images,
        },
        "metadata": metadata or {},
        "languages": languages or {"primary": language, "tagged_parts": {}},
        "acronyms": acronyms or {},
        "validation": validation_summary,
        "build": build_summary,
        "html_validation": html_summary,
        "epubcheck": check,
        "declared_conformance": (metadata or {}).get("conformance") or None,
    }


def _issue_lines(section: dict | None, limit: int | None = None) -> list[str]:
    if not section:
        return []
    rows = section.get("issues") or []
    if limit is not None:
        rows = rows[:limit]
    return [
        "- [%s] %s%s"
        % (
            row.get("level") or "info",
            (row.get("file") or "—") + ": " if row.get("file") else "",
            row.get("message") or "",
        )
        for row in rows
    ]


def report_to_markdown(report: dict[str, Any]) -> str:
    """Versión legible del informe para mostrar o descargar."""
    book = report.get("book") or {}
    validation = report.get("validation") or {}
    lines = [
        "# Informe de accesibilidad · %s" % (book.get("title") or "Obra"),
        "",
        "- **Fuente:** %s" % (book.get("source") or "—"),
        "- **EPUB:** %s" % (book.get("epub_name") or "—"),
        "- **Idioma principal:** %s" % (book.get("language") or "—"),
        "- **Documentos:** %s · **Imágenes:** %s"
        % (book.get("documents", 0), book.get("images", 0)),
        "- **Estado:** %s" % (report.get("status") or "—"),
        "- **Generado:** %s" % (report.get("generated_at") or "—"),
        "",
        "## Idiomas",
        "",
    ]
    languages = report.get("languages") or {}
    tagged = languages.get("tagged_parts") or {}
    lines.append("- Idioma principal: `%s`" % (languages.get("primary") or book.get("language") or "—"))
    if tagged:
        lines.append(
            "- Fragmentos etiquetados: "
            + ", ".join("%s (%d)" % (code, count) for code, count in sorted(tagged.items()))
        )
    else:
        lines.append("- Fragmentos etiquetados: ninguno")
    lines += ["", "## Siglas y glosario", ""]
    acronyms = report.get("acronyms") or {}
    if not acronyms.get("enabled"):
        lines.append("- Marcado de siglas desactivado.")
    else:
        lines.append("- Siglas marcadas: **%s**" % acronyms.get("total", 0))
        applied = acronyms.get("applied") or {}
        if applied:
            lines.append(
                "- Detalle: "
                + ", ".join("%s (%d)" % (key, count) for key, count in sorted(applied.items()))
            )
        if acronyms.get("glossary_generated"):
            lines.append(
                "- Glosario: `%s` (%s entradas)"
                % (acronyms.get("glossary_file") or "glosario.html", acronyms.get("glossary_entries", 0))
            )
        else:
            lines.append("- Glosario: no generado")
        candidates = acronyms.get("unapproved_candidates") or []
        if candidates:
            lines.append(
                "- Posibles siglas sin aprobar (heurística): "
                + ", ".join(
                    "%s (%d)" % (row.get("acronym"), row.get("count"))
                    for row in candidates
                )
            )
    lines += [
        "",
        "## Validación",
        "",
        "- Errores: %s · Advertencias: %s · Ajustes: %s"
        % (
            validation.get("errors", 0),
            validation.get("warnings", 0),
            validation.get("infos", 0),
        ),
    ]
    check = report.get("epubcheck")
    if check is None:
        lines.append("- EPUBCheck: no ejecutado")
    elif not check.get("available"):
        lines.append("- EPUBCheck: no disponible (%s)" % (check.get("output") or "—"))
    elif check.get("ok"):
        lines.append("- EPUBCheck: sin errores")
    else:
        lines.append("- EPUBCheck: con problemas (código %s)" % check.get("returncode"))

    html_section = report.get("html_validation")
    if html_section is not None:
        lines += [
            "",
            "### Validación del HTML de trabajo",
            "",
            "- Errores: %s · Advertencias: %s"
            % (html_section.get("errors", 0), html_section.get("warnings", 0)),
        ]
        lines += _issue_lines(html_section, limit=20)

    lines += ["", "### Validación del EPUB", ""]
    merged = {
        "issues": (validation.get("issues") or [])
        + ((report.get("build") or {}).get("issues") or []),
    }
    issue_lines = _issue_lines(merged, limit=40)
    lines += issue_lines or ["- Sin incidencias."]
    if (merged.get("issues") and len(merged["issues"]) > 40):
        lines.append("- … y %d incidencias más (ver JSON)." % (len(merged["issues"]) - 40))

    onix = report.get("onix")
    if onix:
        lines += [
            "",
            "## ONIX de accesibilidad (Issue 70)",
            "",
            "- Exportado: %s" % ("sí" if onix.get("exported") else "no"),
            "- Códigos List 196 con evidencia: "
            + (
                ", ".join(
                    "%s (%s)" % (item.get("code"), item.get("label"))
                    for item in onix.get("features") or []
                )
                or "ninguno"
            ),
        ]
        withheld = onix.get("withheld") or []
        if withheld:
            lines.append(
                "- Omitidos hasta confirmación manual/certificación: "
                + ", ".join(item.get("code") for item in withheld)
            )
        warnings = onix.get("warnings") or []
        if warnings:
            lines.append("- Avisos ONIX: " + "; ".join(warnings))
    lines += [
        "",
        "> La declaración `dcterms:conformsTo` solo es válida si se activó tras la",
        "> revisión manual/ACE correspondiente. Este informe no sustituye esa revisión.",
        "",
    ]
    return "\n".join(lines)
