"""Informe de corrección de metadatos de EPUB (esquema ``epub_fix/1``)."""

from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import datetime, timezone
from typing import Any

SCHEMA = "epub_fix/1"

_ORIGIN_LABELS = {
    "derived_evidence": "evidencia del contenido",
    "derived_content": "contenido del libro",
    "user_input": "confirmado por la persona",
    "convention": "convención EPUB",
    "filename": "nombre del archivo",
}


def _audit_summary(report: dict[str, Any] | None) -> dict[str, Any]:
    report = report or {}
    findings = report.get("findings") or []
    return {
        "status": report.get("status", ""),
        "summary": report.get("summary") or {},
        "codes": sorted({str(item.get("code") or "") for item in findings}),
    }


def build_fix_report(
    *,
    source_name: str,
    source_sha256: str = "",
    source_kind: str = "",
    source_size: int = 0,
    source_version: str = "",
    audit_before: dict[str, Any] | None = None,
    changes: list[dict[str, Any]] | None = None,
    pending: list[dict[str, Any]] | None = None,
    verification: dict[str, Any] | None = None,
    output_name: str = "",
    output_sha256: str = "",
    output_size: int = 0,
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Construye el informe serializable de una corrección de metadatos."""
    change_list = list(changes or [])
    pending_list = list(pending or [])
    changed = bool(change_list)
    counts = Counter(
        item.get("origin", "desconocido") for item in change_list
    )
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "ok" if changed else "unchanged",
        "changed": changed,
        "input": {
            "name": source_name,
            "kind": source_kind,
            "size_bytes": source_size,
            "sha256": source_sha256,
            "epub_version": source_version,
        },
        "output": {
            "name": output_name,
            "size_bytes": output_size,
            "sha256": output_sha256,
        },
        "summary": {
            "changes": len(change_list),
            "pending": len(pending_list),
            "by_origin": dict(sorted(counts.items())),
        },
        "audit_before": _audit_summary(audit_before),
        "changes": change_list,
        "pending": pending_list,
        "verification": verification or {},
        "limitations": list(limitations or []),
    }


def _md_escape(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _format_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or "—"
    if value is None or str(value).strip() == "":
        return "—"
    return str(value)


def fix_report_to_csv(report: dict[str, Any]) -> str:
    """Exporta cambios aplicados y decisiones pendientes en CSV."""
    report = report or {}
    columns = [
        "Tipo",
        "Campo",
        "Archivo",
        "Acción",
        "Antes",
        "Después",
        "Hallazgo",
        "Origen/Estado",
        "Confirmado",
        "Nota",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for item in report.get("changes") or []:
        writer.writerow(
            {
                "Tipo": "cambio",
                "Campo": item.get("field") or "",
                "Archivo": item.get("file") or "",
                "Acción": item.get("action") or "",
                "Antes": _format_value(item.get("before")),
                "Después": _format_value(item.get("after")),
                "Hallazgo": item.get("finding_code") or "",
                "Origen/Estado": item.get("origin") or "",
                "Confirmado": "sí" if item.get("confirmed") else "no",
                "Nota": item.get("note") or "",
            }
        )
    for item in report.get("pending") or []:
        writer.writerow(
            {
                "Tipo": "pendiente",
                "Campo": item.get("field") or item.get("key") or "",
                "Archivo": item.get("file") or "",
                "Acción": "",
                "Antes": "",
                "Después": _format_value(item.get("value")),
                "Hallazgo": item.get("finding_code") or "manual",
                "Origen/Estado": item.get("kind") or "pending",
                "Confirmado": "no",
                "Nota": item.get("message") or "",
            }
        )
    return buffer.getvalue()


def fix_report_to_markdown(report: dict[str, Any]) -> str:
    """Devuelve un resumen legible del informe de corrección."""
    input_info = report.get("input") or {}
    output_info = report.get("output") or {}
    summary = report.get("summary") or {}
    lines: list[str] = ["# Corrección de metadatos EPUB", ""]
    lines.append("- **Archivo de entrada:** %s" % (input_info.get("name") or "—"))
    lines.append("- **Estado:** %s" % (report.get("status") or "—"))
    lines.append(
        "- **Cambios aplicados:** %s · **Decisiones pendientes:** %s"
        % (summary.get("changes", 0), summary.get("pending", 0))
    )
    if output_info.get("name"):
        lines.append(
            "- **EPUB corregido:** %s (%s bytes)"
            % (output_info.get("name"), output_info.get("size_bytes", 0))
        )
    lines.append("")

    lines.append("## Cambios aplicados")
    lines.append("")
    changes = report.get("changes") or []
    if not changes:
        lines.append("No se aplicaron cambios de metadatos.")
    else:
        lines.append("| Campo | Acción | Antes | Después | Motivo | Origen |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for change in changes:
            origin = str(change.get("origin") or "")
            origin_label = _ORIGIN_LABELS.get(origin, origin)
            lines.append(
                "| %s | %s | %s | %s | %s | %s |"
                % (
                    _md_escape(change.get("field")),
                    _md_escape(change.get("action")),
                    _md_escape(_format_value(change.get("before"))),
                    _md_escape(_format_value(change.get("after"))),
                    _md_escape(change.get("finding_code") or change.get("note") or ""),
                    _md_escape(origin_label),
                )
            )
    lines.append("")

    lines.append("## Decisiones pendientes")
    lines.append("")
    pending = report.get("pending") or []
    if not pending:
        lines.append("Sin decisiones pendientes.")
    else:
        for item in pending:
            lines.append(
                "- **%s** (%s): %s"
                % (
                    item.get("field") or item.get("key") or "—",
                    item.get("finding_code") or "manual",
                    item.get("message") or "Requiere confirmación.",
                )
            )
    lines.append("")

    verification = report.get("verification") or {}
    lines.append("## Verificación posterior")
    lines.append("")
    if not verification:
        lines.append("No se ejecutó la verificación posterior.")
    else:
        lines.append("- **Estado de la reauditoría:** %s" % verification.get("status", "—"))
        v_summary = verification.get("summary") or {}
        lines.append(
            "- **Hallazgos:** %s errores, %s avisos"
            % (v_summary.get("errors", 0), v_summary.get("warnings", 0))
        )
        resolved = verification.get("resolved_codes") or []
        remaining = verification.get("remaining_codes") or []
        lines.append(
            "- **Códigos resueltos:** %s"
            % (", ".join(resolved) if resolved else "ninguno")
        )
        lines.append(
            "- **Códigos que permanecen:** %s"
            % (", ".join(remaining) if remaining else "ninguno")
        )
        new_errors = verification.get("new_error_findings") or []
        if new_errors:
            lines.append("- **Errores nuevos:** %s" % ", ".join(new_errors))
    lines.append("")

    limitations = report.get("limitations") or []
    if limitations:
        lines.append("## Limitaciones")
        lines.append("")
        for note in limitations:
            lines.append("- %s" % note)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
